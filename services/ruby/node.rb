# frozen_string_literal: true

# The Ruby service node: a small HTTP server on TCPServer, one thread per connection.
#
#   ruby node.rb parse
#   ruby node.rb serve name=notify port=9005 work_ms=1 collector=9000
require "socket"
require "net/http"
require_relative "lib/trace"

def parse_args(args)
  c = { name: "", port: 0, work_ms: 0, calls: [], collector: "", offset_us: 0, mode: "propagate", percent: 100, tracing: true }
  args.each do |arg|
    key, value = arg.split("=", 2)
    value ||= ""
    case key
    when "name", "collector" then c[key.to_sym] = value
    when "port", "work_ms" then c[key.to_sym] = value.to_i
    when "offset_ms" then c[:offset_us] = value.to_i * 1000
    when "tracing" then c[:tracing] = value != "0"
    when "sampling"
      mode, percent = value.split(":")
      c[:mode] = mode
      c[:percent] = (percent || "100").to_i
    when "calls"
      c[:calls] = value.split(",").select { |item| item.include?(":") }.map { |item| item.split(":") }
    end
  end
  c
end

def now(config)
  Process.clock_gettime(Process::CLOCK_REALTIME, :microsecond) + config[:offset_us]
end

def get(port, headers)
  http = Net::HTTP.new("127.0.0.1", port.to_i)
  http.open_timeout = 5
  http.read_timeout = 10
  http.get("/work", headers).code.to_i
rescue StandardError
  0
end

def export(config, lines)
  http = Net::HTTP.new("127.0.0.1", config[:collector].to_i)
  http.open_timeout = 2
  http.read_timeout = 2
  http.post("/v1/spans", lines.map { |l| "#{l}\n" }.join, "Content-Type" => "application/x-ndjson")
rescue StandardError
  nil # a collector that is down must not break the service
end

def respond(socket, code, body)
  reason = { 200 => "OK", 404 => "Not Found", 500 => "Internal Server Error" }[code]
  socket.write("HTTP/1.1 #{code} #{reason}\r\nContent-Length: #{body.bytesize}\r\nConnection: close\r\n\r\n#{body}")
  socket.close
end

def handle(socket, config)
  first = socket.gets or return socket.close
  path = first.split[1]
  headers = {}
  while (line = socket.gets)
    line = line.chomp
    break if line.empty?

    name, value = line.split(":", 2)
    headers[name.downcase] = value.to_s
  end
  return respond(socket, 200, "ok") if path == "/health"
  return respond(socket, 404, "not found") unless path == "/work"

  parent = Trace.parse_traceparent(headers.fetch("traceparent", ""))
  trace_id = parent ? parent.trace_id : Trace.new_trace_id
  parent_id = parent ? parent.span_id : ""
  flags = parent ? parent.flags : "01"
  baggage = headers.fetch("baggage", "").strip
  server_id = Trace.new_span_id
  start = now(config)
  sampled = flags.to_i(16) & 1 == 1
  sampled = server_id[0, 8].to_i(16) % 100 < config[:percent] if config[:mode] == "independent"
  fault = Trace.parse_fault(baggage)
  hit = !fault.nil? && fault.applies?(config[:name], trace_id)
  sleep((config[:work_ms] + (hit && fault.kind == "latency" ? fault.millis : 0)) / 1000.0)
  status = "ok"
  spans = []
  if hit && fault.kind == "error"
    status = "error"
  else
    config[:calls].each do |peer, port|
      client_id = Trace.new_span_id
      client_start = now(config)
      out = {}
      out["traceparent"] = Trace::Context.new(trace_id, client_id, flags).format if config[:tracing]
      out["baggage"] = baggage unless baggage.empty?
      client_status = get(port, out) == 200 ? "ok" : "error"
      status = "error" if client_status == "error"
      spans << Trace.span_json(trace_id, client_id, server_id, config[:name], "client", peer, client_start, now(config), client_status)
    end
  end
  spans << Trace.span_json(trace_id, server_id, parent_id, config[:name], "server", "", start, now(config), status)
  respond(socket, status == "ok" ? 200 : 500, status)
  export(config, spans) if config[:tracing] && sampled && !config[:collector].empty?
rescue StandardError
  socket.close unless socket.closed?
end

def parse_loop
  lines = $stdin.binmode.read.force_encoding("UTF-8").scrub("\uFFFD").split("\n", -1)
  lines.pop
  out = lines.map do |line|
    ctx = Trace.parse_traceparent(line)
    ctx ? "ok #{ctx.trace_id} #{ctx.span_id} #{ctx.flags}" : "invalid"
  end
  $stdout.write(out.map { |l| "#{l}\n" }.join)
end

if $PROGRAM_NAME == __FILE__
  case ARGV[0]
  when "parse" then parse_loop
  when "serve"
    config = parse_args(ARGV[1..])
    server = TCPServer.new("127.0.0.1", config[:port])
    loop do
      socket = server.accept
      Thread.new { handle(socket, config) }
    end
  else
    warn "usage: node.rb parse | node.rb serve name=... port=... [...]"
    exit 2
  end
end

# frozen_string_literal: true

# Trace context, baggage faults and span encoding: the Ruby implementation of spec/SPEC.md.
require "securerandom"

module Trace
  Context = Struct.new(:trace_id, :span_id, :flags) do
    def format
      "00-#{trace_id}-#{span_id}-#{flags}"
    end

    def sampled?
      flags.to_i(16) & 1 == 1
    end
  end

  Fault = Struct.new(:service, :kind, :percent, :millis) do
    def applies?(name, trace_id)
      service == name && Trace.bucket(trace_id) < percent
    end
  end

  TRACEPARENT = /\A([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})(-.*)?\z/m

  # The context in a traceparent header value, or nil if it is not valid.
  def self.parse_traceparent(header)
    # Not String#strip: that also removes NUL, vertical tab, form feed and carriage return.
    m = TRACEPARENT.match(header.sub(/\A[ \t]+/, "").sub(/[ \t]+\z/, ""))
    return nil unless m

    version, trace_id, span_id, flags, rest = m.captures
    return nil if version == "ff" || trace_id.delete("0").empty? || span_id.delete("0").empty?
    return nil if version == "00" && !rest.nil?

    Context.new(trace_id, span_id, flags)
  end

  def self.random_hex(bytes)
    loop do
      value = SecureRandom.hex(bytes)
      return value unless value.delete("0").empty?
    end
  end

  def self.new_trace_id = random_hex(16)
  def self.new_span_id = random_hex(8)

  # The `fault` entry of a baggage header (fault=service:kind:percent:millis), or nil.
  def self.parse_fault(baggage)
    baggage.split(",").each do |raw|
      key, value = raw.strip.split("=", 2)
      next unless key == "fault" && !value.nil?

      parts = value.split(":", -1)
      return nil unless parts.length == 4 && %w[latency error].include?(parts[1])
      return nil unless parts[2].match?(/\A[0-9]+\z/) && parts[3].match?(/\A[0-9]+\z/)

      percent = parts[2].to_i
      return nil if percent > 100

      return Fault.new(parts[0], parts[1], percent, parts[3].to_i)
    end
    nil
  end

  # 0..99 from the last eight hex characters of the trace id; the same in every language.
  def self.bucket(trace_id)
    trace_id[24, 8].to_i(16) % 100
  end

  def self.span_json(trace_id, span_id, parent_id, service, kind, peer, start_us, end_us, status)
    %({"trace_id":"#{trace_id}","span_id":"#{span_id}","parent_id":"#{parent_id}","service":"#{service}","kind":"#{kind}",) +
      %("peer":"#{peer}","start_us":#{start_us},"end_us":#{end_us},"status":"#{status}"})
  end
end

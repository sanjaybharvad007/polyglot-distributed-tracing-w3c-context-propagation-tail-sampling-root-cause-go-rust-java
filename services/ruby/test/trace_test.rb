# frozen_string_literal: true

require "minitest/autorun"
require "json"
require "set"
require_relative "../lib/trace"

class TraceTest < Minitest::Test
  T = "0af7651916cd43dd8448eb211c80319c"
  S = "b7ad6b7169203331"

  def test_shared_vectors
    n = 0
    File.readlines(File.join(__dir__, "../../../spec/traceparent_vectors.txt"), chomp: true, encoding: "UTF-8").each do |line|
      fields = line.split(" ")
      next if fields.length < 2 || fields[0].start_with?("#")

      header = fields[1] == "-" ? "" : [fields[1]].pack("H*").force_encoding("UTF-8")
      assert_equal fields[0] == "ok", !Trace.parse_traceparent(header).nil?, "#{header.inspect} should be #{fields[0]}"
      n += 1
    end
    assert_operator n, :>=, 40
  end

  def test_parse_returns_the_fields_and_format_inverts_it
    ctx = Trace.parse_traceparent("  00-#{T}-#{S}-01\t")
    assert_equal [T, S, "01"], ctx.to_a
    assert_equal "00-#{T}-#{S}-01", ctx.format
    assert_equal ctx, Trace.parse_traceparent(ctx.format)
  end

  def test_a_header_followed_by_a_newline_and_more_is_invalid
    # In Ruby ^ and $ match at every line; the pattern must be anchored with \A and \z.
    assert_nil Trace.parse_traceparent("garbage\n00-#{T}-#{S}-01")
    assert_nil Trace.parse_traceparent("00-#{T}-#{S}-01\nmore")
  end

  def test_sampled_bit
    assert_equal [false, true, false, true, true, false], %w[00 01 02 03 ff fe].map { |f| Trace::Context.new(T, S, f).sampled? }
  end

  def test_generated_ids_are_valid_and_distinct
    seen = Set.new
    1000.times do
      tr = Trace.new_trace_id
      sp = Trace.new_span_id
      assert_match(/\A[0-9a-f]{32}\z/, tr)
      assert_match(/\A[0-9a-f]{16}\z/, sp)
      assert seen.add?(tr) && seen.add?(sp)
      refute_nil Trace.parse_traceparent(Trace::Context.new(tr, sp, "01").format)
    end
  end

  def test_fault_in_baggage
    assert_equal ["pricing", "latency", 20, 40], Trace.parse_fault("user=alice, fault=pricing:latency:20:40 ,other=1").to_a
    ["", "user=alice", "fault=pricing:latency:20", "fault=pricing:slow:20:40", "fault=pricing:error:101:0", "fault=pricing:error:-1:0",
     "fault=pricing:error:x:0", "fault"].each { |bad| assert_nil Trace.parse_fault(bad), bad }
  end

  def test_bucket_is_the_last_eight_hex_characters_modulo_100
    id = "0af7651916cd43dd8448eb21000000c7"
    assert_equal 99, Trace.bucket(id)
    assert_equal 0, Trace.bucket("0af7651916cd43dd8448eb2100000064")
    assert_equal 4_294_967_295 % 100, Trace.bucket("0af7651916cd43dd8448eb21ffffffff")
    assert Trace::Fault.new("pricing", "error", 100, 0).applies?("pricing", id)
    refute Trace::Fault.new("pricing", "error", 100, 0).applies?("orders", id)
    refute Trace::Fault.new("pricing", "error", 99, 0).applies?("pricing", id)
  end

  def test_span_json_parses_back
    line = Trace.span_json(T, S, "", "orders", "client", "pricing", 1_700_000_000_000_001, 1_700_000_000_000_900, "error")
    assert_equal({ "trace_id" => T, "span_id" => S, "parent_id" => "", "service" => "orders", "kind" => "client", "peer" => "pricing",
                   "start_us" => 1_700_000_000_000_001, "end_us" => 1_700_000_000_000_900, "status" => "error" }, JSON.parse(line))
  end
end

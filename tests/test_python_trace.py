"""The Python implementation of the spec, by itself."""
import json

from tracenode import node, trace
from conftest import vectors

T, S = "0af7651916cd43dd8448eb211c80319c", "b7ad6b7169203331"


def test_shared_vectors():
    cases = vectors()
    assert len(cases) >= 40
    for expect, header in cases:
        assert (trace.parse_traceparent(header) is not None) == (expect == "ok"), repr(header)


def test_parse_returns_the_fields_and_format_inverts_it():
    ctx = trace.parse_traceparent(f"  00-{T}-{S}-01\t")
    assert (ctx.trace_id, ctx.span_id, ctx.flags) == (T, S, "01")
    assert ctx.format() == f"00-{T}-{S}-01"
    assert trace.parse_traceparent(ctx.format()) == ctx


def test_sampled_bit():
    assert [trace.Context(T, S, f).sampled for f in ("00", "01", "02", "03", "ff", "fe")] == [False, True, False, True, True, False]


def test_generated_ids_are_valid_and_distinct():
    seen = set()
    for _ in range(1000):
        tr, sp = trace.new_trace_id(), trace.new_span_id()
        assert len(tr) == 32 and len(sp) == 16 and tr not in seen and sp not in seen
        seen |= {tr, sp}
        assert trace.parse_traceparent(trace.Context(tr, sp, "01").format())


def test_fault_in_baggage():
    assert trace.parse_fault("user=alice, fault=pricing:latency:20:40 ,other=1") == trace.Fault("pricing", "latency", 20, 40)
    for bad in ["", "user=alice", "fault=pricing:latency:20", "fault=pricing:slow:20:40", "fault=pricing:error:101:0", "fault=pricing:error:-1:0",
                "fault=pricing:error:x:0", "fault", "fault=pricing:error:٣:0"]:
        assert trace.parse_fault(bad) is None, bad


def test_bucket_is_the_last_eight_hex_characters_modulo_100():
    tid = "0af7651916cd43dd8448eb21000000c7"
    assert trace.bucket(tid) == 99 and trace.bucket("0af7651916cd43dd8448eb2100000064") == 0
    assert trace.bucket("0af7651916cd43dd8448eb21ffffffff") == 4294967295 % 100
    assert trace.Fault("pricing", "error", 100, 0).applies("pricing", tid)
    assert not trace.Fault("pricing", "error", 100, 0).applies("orders", tid)
    assert not trace.Fault("pricing", "error", 99, 0).applies("pricing", tid)


def test_span_json_parses_back():
    line = trace.span_json(T, S, "", "orders", "client", "pricing", 1700000000000001, 1700000000000900, "error")
    assert json.loads(line) == {"trace_id": T, "span_id": S, "parent_id": "", "service": "orders", "kind": "client", "peer": "pricing",
                                "start_us": 1700000000000001, "end_us": 1700000000000900, "status": "error"}


def test_node_arguments():
    c = node.parse_args(["name=orders", "port=9002", "work_ms=3", "calls=inventory:9003,pricing:9004", "collector=9000", "offset_ms=-20", "sampling=independent:10", "tracing=0", "split_reply=1"])
    assert c == {"name": "orders", "port": 9002, "work_ms": 3, "calls": [("inventory", "9003"), ("pricing", "9004")], "collector": "9000",
                 "offset_us": -20000, "mode": "independent", "percent": 10, "tracing": False, "split_reply": True}
    assert node.parse_args(["name=x", "port=1", "calls="])["calls"] == []

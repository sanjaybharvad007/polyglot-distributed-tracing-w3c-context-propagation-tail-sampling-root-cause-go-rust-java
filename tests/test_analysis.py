"""The SQL reports and the skew estimator on spans written by hand, so every expected number can be checked by eye."""
import pytest

from tracekit import analysis, skew


def sp(trace, span, parent, service, kind, start, end, status="ok", peer=""):
    return {"trace_id": trace, "span_id": span, "parent_id": parent, "service": service, "kind": kind, "peer": peer, "start_us": start, "end_us": end, "status": status}


def trace(tid, b_work=100, b_status="ok", c_missing=False):
    """a calls b, then c. Times in microseconds: every hop costs 10 on the wire each way."""
    failed = b_status == "error"
    spans = [
        sp(tid, "a-srv", "", "a", "server", 0, 400 + b_work, "error" if failed else "ok"),
        sp(tid, "a-b", "a-srv", "a", "client", 50, 70 + b_work, b_status, "b"),
        sp(tid, "b-srv", "a-b", "b", "server", 60, 60 + b_work, b_status),
        sp(tid, "a-c", "a-srv", "a", "client", 100 + b_work, 300 + b_work, "ok", "c"),
    ]
    if not c_missing:
        spans.append(sp(tid, "c-srv", "a-c", "c", "server", 110 + b_work, 290 + b_work))
    return spans


@pytest.fixture
def con():
    spans = trace("t1") + trace("t2") + trace("t3", b_status="error") + trace("t4", c_missing=True)
    spans.append(sp("t5", "x-srv", "gone", "c", "server", 0, 10))
    spans.append(sp("t5", "y-srv", "also-gone", "b", "server", 20, 30))
    return analysis.connect(spans)


def test_trace_summary(con):
    rows = {r["trace_id"]: r for r in analysis.run(con, "trace_summary")}
    assert rows["t1"]["spans"] == 5 and rows["t1"]["services"] == 3 and rows["t1"]["duration_us"] == 500 and not rows["t1"]["has_error"]
    assert rows["t3"]["has_error"] and rows["t1"]["fragments"] == 1
    assert rows["t5"]["fragments"] == 2


def test_completeness(con):
    assert analysis.run(con, "completeness") == [{"traces": 5, "whole": 4, "in_pieces": 1}]


def test_service_graph(con):
    rows = {(r["caller"], r["callee"]): r for r in analysis.run(con, "service_graph")}
    assert set(rows) == {("a", "b"), ("a", "c")}
    ab = rows[("a", "b")]
    assert (ab["calls"], ab["failed"]) == (4, 1)
    assert (ab["caller_wait_p50_ms"], ab["callee_work_p50_ms"], ab["gap_p50_ms"]) == (0.12, 0.1, 0.02)
    assert rows[("a", "c")]["calls"] == 3                      # t4's callee span never arrived


def test_self_time_subtracts_the_calls(con):
    rows = {r["service"]: r for r in analysis.run(con, "self_time_by_service")}
    # a: 500 inclusive, minus calls of 120 and 200 -> 180 of its own
    assert rows["a"]["self_p50_ms"] == 0.18 and rows["a"]["inclusive_p50_ms"] == 0.5
    assert rows["b"]["self_p50_ms"] == rows["b"]["inclusive_p50_ms"] == 0.1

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


def test_error_origin_is_the_deepest_failure(con):
    assert analysis.run(con, "error_origin") == [{"service": "b", "errors_started_here": 1}]
    naive = analysis.run(con, "error_spans_by_service")
    assert naive[0] == {"service": "a", "error_spans": 2} and naive[1] == {"service": "b", "error_spans": 1}
    assert analysis.blame_errors(con) == {"by_error_spans": ["a", "b"], "by_origin": ["b"]}


def test_causality_violations(con):
    assert analysis.run(con, "causality_violations") == [{"calls": 7, "violations": 0}]
    skewed = analysis.connect([{**s, "start_us": s["start_us"] + 1000, "end_us": s["end_us"] + 1000} if s["service"] == "b" else s for s in trace("t1")])
    assert analysis.run(skewed, "causality_violations") == [{"calls": 2, "violations": 1}]


def test_blame_latency_separates_own_time_from_waiting():
    spans = []
    for i in range(40):
        spans += trace(f"t{i:02d}", b_work=5000 if i < 4 else 100)              # b is slow in a tenth of the traces
    blame = analysis.blame_latency(analysis.connect(spans))
    assert blame["by_self_time"][0] == "b"
    assert blame["self_excess_ms"]["b"] == pytest.approx(4.9) and blame["self_excess_ms"]["a"] == pytest.approx(0)
    assert blame["inclusive_excess_ms"]["a"] == pytest.approx(4.9), "the caller's own latency rises by the same amount: it cannot tell who is at fault"
    assert blame["by_inclusive_time"][0] == "a", "ties go to the alphabetically first service, which here is the innocent caller"


def test_every_named_query_runs_on_an_empty_table():
    con = analysis.connect([])
    for name in analysis.queries():
        analysis.run(con, name)
    assert len(analysis.queries()) == 7


def test_skew_is_estimated_and_removed():
    spans = [s for i in range(20) for s in trace(f"t{i:02d}")]
    shifted = [{**s, "start_us": s["start_us"] + {"b": 70_000, "c": -30_000}.get(s["service"], 0), "end_us": s["end_us"] + {"b": 70_000, "c": -30_000}.get(s["service"], 0)} for s in spans]
    assert skew.violations(spans) == (0, 40) and skew.violations(shifted) == (40, 40)
    offsets = skew.service_offsets(shifted, "a")
    assert offsets == {"a": 0.0, "b": 70_000.0, "c": -30_000.0}, "the hand-made traces are symmetric, so the estimate is exact"
    assert skew.violations(skew.correct(shifted, offsets)) == (0, 40)
    edges = skew.edge_offsets(shifted)
    assert edges[("a", "b")] == {"offset_us": 70_000.0, "max_error_us": 10.0, "calls": 20}


def test_skew_error_is_bounded_by_the_asymmetry():
    """Request takes 30 on the wire, reply 10: the estimate is off by half the difference, 10, and within the stated bound of 20."""
    spans = [sp("t", "a-srv", "", "a", "server", 0, 500), sp("t", "a-b", "a-srv", "a", "client", 100, 240, peer="b"), sp("t", "b-srv", "a-b", "b", "server", 130, 230)]
    edge = skew.edge_offsets(spans)[("a", "b")]
    assert edge["offset_us"] == 10.0 and edge["max_error_us"] == 20.0


def test_offsets_add_up_along_a_chain():
    spans = [sp("t", "a-srv", "", "a", "server", 0, 1000), sp("t", "a-b", "a-srv", "a", "client", 100, 900, peer="b"),
             sp("t", "b-srv", "a-b", "b", "server", 5100, 5900), sp("t", "b-c", "b-srv", "b", "client", 5200, 5800, peer="c"),
             sp("t", "c-srv", "b-c", "c", "server", 2200, 2800)]
    assert skew.service_offsets(spans, "a") == {"a": 0.0, "b": 5000.0, "c": 2000.0}


def test_waterfall_draws_children_under_parents():
    text = analysis.waterfall(trace("t1", b_status="error"), width=40)
    lines = text.splitlines()
    assert len(lines) == 5
    assert lines[0].startswith("a!") and lines[1].startswith("  a -> b!") and lines[2].startswith("    b!") and lines[3].startswith("  a -> c ")
    assert lines[0].count("#") == 40 and lines[0].rstrip().endswith("0.50 ms")
    assert analysis.waterfall([]) == ""

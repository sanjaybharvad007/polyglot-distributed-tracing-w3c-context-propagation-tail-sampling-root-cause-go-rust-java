"""The six services as real processes, one per language, with a real collector."""
import collections

import pytest

from tracekit import analysis, cluster, load
from conftest import available

needs_all = pytest.mark.skipif(not all(available(l) for l in ("go", "python", "java", "typescript", "rust", "ruby")), reason="needs all six toolchains")

# (service, kind, peer) -> parent's (service, kind, peer), for the default system.
TREE = {
    ("gateway", "server", ""): None,
    ("gateway", "client", "orders"): ("gateway", "server", ""),
    ("orders", "server", ""): ("gateway", "client", "orders"),
    ("orders", "client", "inventory"): ("orders", "server", ""),
    ("orders", "client", "pricing"): ("orders", "server", ""),
    ("inventory", "server", ""): ("orders", "client", "inventory"),
    ("inventory", "client", "notify"): ("inventory", "server", ""),
    ("notify", "server", ""): ("inventory", "client", "notify"),
    ("pricing", "server", ""): ("orders", "client", "pricing"),
    ("pricing", "client", "ledger"): ("pricing", "server", ""),
    ("ledger", "server", ""): ("pricing", "client", "ledger"),
}


def by_trace(spans):
    out = collections.defaultdict(list)
    for s in spans:
        out[s["trace_id"]].append(s)
    return out


@pytest.fixture(scope="module")
def run():
    """One cluster and one batch of traffic, shared by the read-only tests below."""
    with cluster.Cluster() as c:
        plain = load.run(c.url, 40, threads=2, seed=1)
        unsampled = load.run(c.url, 10, seed=2, head_percent=0)
        slow = load.run(c.url, 60, seed=3, baggage="fault=pricing:latency:30:40")
        failing = load.run(c.url, 60, seed=4, baggage="tenant=acme, fault=notify:error:25:0")
        rootless = [load.request(c.url) for _ in range(5)]
        garbage = [load.request(c.url, trace_id="0" * 32) for _ in range(5)]              # an invalid header
        stats = c.flush()
        yield {"c": c, "plain": plain, "unsampled": unsampled, "slow": slow, "failing": failing, "rootless": rootless, "garbage": garbage,
               "stats": stats, "traces": by_trace(c.spans()), "con": analysis.connect(c.spans_path)}


@needs_all
def test_every_trace_crosses_all_six_languages_with_the_right_shape(run):
    for r in run["plain"]:
        spans = run["traces"][r["trace_id"]]
        assert r["status"] == 200 and len(spans) == 11
        ids = {s["span_id"]: (s["service"], s["kind"], s["peer"]) for s in spans}
        assert len(ids) == 11, "span ids must be unique within a trace"
        for s in spans:
            assert TREE[(s["service"], s["kind"], s["peer"])] == ids.get(s["parent_id"]), s
            assert s["end_us"] >= s["start_us"] and s["status"] == "ok"


@needs_all
def test_callee_spans_lie_inside_caller_spans(run):
    assert analysis.run(run["con"], "causality_violations")[0]["violations"] == 0


@needs_all
def test_unsampled_traces_are_served_and_not_exported(run):
    assert all(r["status"] == 200 for r in run["unsampled"])
    assert not any(r["trace_id"] in run["traces"] for r in run["unsampled"])


@needs_all
def test_latency_fault_hits_exactly_the_traces_its_percentage_selects(run):
    for r in run["slow"]:
        pricing = next(s for s in run["traces"][r["trace_id"]] if s["service"] == "pricing" and s["kind"] == "server")
        ms = (pricing["end_us"] - pricing["start_us"]) / 1000
        if load.bucket(r["trace_id"]) < 30:
            assert ms >= 40, "the fault applies: every language computes the same bucket from the trace id"
        else:
            assert ms < 30
    assert 5 < sum(load.bucket(r["trace_id"]) < 30 for r in run["slow"]) < 35


@needs_all
def test_error_fault_propagates_up_and_baggage_crosses_every_hop(run):
    """notify is three calls below the gateway and written in Ruby; the baggage has to survive Go, Python and Java."""
    hit = [r for r in run["failing"] if load.bucket(r["trace_id"]) < 25]
    assert len(hit) > 5
    for r in run["failing"]:
        spans = run["traces"][r["trace_id"]]
        failed = {(s["service"], s["kind"], s["peer"]) for s in spans if s["status"] == "error"}
        if r in hit:
            assert r["status"] == 500
            assert failed == {("notify", "server", ""), ("inventory", "client", "notify"), ("inventory", "server", ""),
                              ("orders", "client", "inventory"), ("orders", "server", ""), ("gateway", "client", "orders"), ("gateway", "server", "")}
            assert len(spans) == 11, "orders still calls pricing after inventory failed"
        else:
            assert r["status"] == 200 and not failed


@needs_all
def test_requests_without_a_valid_traceparent_start_a_new_trace(run):
    assert all(r["status"] == 200 for r in run["rootless"] + run["garbage"])
    known = {r["trace_id"] for key in ("plain", "slow", "failing") for r in run[key]}
    fresh = [spans for trace_id, spans in run["traces"].items() if trace_id not in known]
    assert len(fresh) == 10 and "0" * 32 not in run["traces"]
    for spans in fresh:
        root = next(s for s in spans if s["service"] == "gateway" and s["kind"] == "server")
        assert root["parent_id"] == "" and len(spans) == 11


@needs_all
def test_collector_counts_agree_with_the_file(run):
    stats = run["stats"]
    assert stats["spans_invalid"] == 0 and stats["buffered_traces"] == 0
    assert stats["spans_written"] == sum(len(v) for v in run["traces"].values()) == stats["spans_received"]
    assert stats["traces_kept"] == len(run["traces"]) == 40 + 60 + 60 + 10
    assert analysis.run(run["con"], "completeness") == [{"traces": 170, "whole": 170, "in_pieces": 0}]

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


@needs_all
def test_reports_find_the_injected_faults(run):
    assert analysis.run(run["con"], "error_origin")[0]["service"] == "notify"
    assert analysis.run(run["con"], "error_spans_by_service")[0]["service"] != "notify"
    assert analysis.blame_latency(run["con"])["by_self_time"][0] == "pricing"
    graph = {(r["caller"], r["callee"]): r for r in analysis.run(run["con"], "service_graph")}
    assert set(graph) == {("gateway", "orders"), ("orders", "inventory"), ("orders", "pricing"), ("inventory", "notify"), ("pricing", "ledger")}
    assert graph[("inventory", "notify")]["failed"] == sum(load.bucket(r["trace_id"]) < 25 for r in run["failing"])


@pytest.mark.parametrize("lang", ["go", "python", "java", "typescript", "rust", "ruby"])
def test_each_language_works_as_root_and_as_leaf(lang):
    """Two nodes of the same language: the first has to extract, create spans, inject and export; the second to extract and export."""
    if not available(lang):
        pytest.skip(f"{lang} is not installed")
    with cluster.Cluster(cluster.chain([lang, lang]), work_ms=2) as c:
        results = load.run(c.url, 6, seed=5) + [load.request(c.url)]
        failing = load.run(c.url, 4, seed=6, baggage=f"fault=s1-{lang}:error:100:0")
        c.flush()
        traces = by_trace(c.spans())
    assert all(r["status"] == 200 for r in results) and all(r["status"] == 500 for r in failing)
    assert len(traces) == 11
    for r in results[:6]:
        spans = sorted(traces[r["trace_id"]], key=lambda s: (s["service"], s["kind"]))
        assert [(s["service"], s["kind"], s["peer"]) for s in spans] == [(f"s0-{lang}", "client", f"s1-{lang}"), (f"s0-{lang}", "server", ""), (f"s1-{lang}", "server", "")]
        client, server, leaf = spans
        assert server["parent_id"] == "00f067aa0ba902b7" and client["parent_id"] == server["span_id"] and leaf["parent_id"] == client["span_id"]
        assert server["start_us"] <= client["start_us"] <= leaf["start_us"] <= leaf["end_us"] <= client["end_us"] <= server["end_us"]
        # Node's timers run on a clock that is refreshed once per loop turn, so a 2 ms timer can fire after little
        # more than 1 ms of real time. The other five languages sleep for at least what they were asked.
        assert leaf["end_us"] - leaf["start_us"] >= (1000 if lang == "typescript" else 2000), "the node should have worked for its 2 ms"
        assert abs(server["start_us"] / 1e6 - __import__("time").time()) < 120, "timestamps are microseconds since 1970"


def test_tracing_switched_off_exports_and_injects_nothing():
    with cluster.Cluster(cluster.chain(["go", "python"]), tracing=False) as c:
        assert all(r["status"] == 200 for r in load.run(c.url, 5, seed=7))
        assert c.flush()["spans_received"] == 0


def test_independent_sampling_breaks_traces_into_pieces():
    with cluster.Cluster(cluster.chain(["go", "python", "go", "python"]), sampling="independent:50") as c:
        load.run(c.url, 80, seed=8)
        c.flush()
        con = analysis.connect(c.spans_path)
    summary = analysis.run(con, "trace_summary")
    assert 0 < sum(t["spans"] == 7 for t in summary) < 20, "about one trace in sixteen is kept by all four services"
    assert any(t["fragments"] > 1 for t in summary), "some traces arrive as disconnected pieces"


def test_clock_offset_argument_shifts_timestamps():
    with cluster.Cluster(cluster.chain(["go", "rust"]), offsets_ms={"s1-rust": 500}) as c:
        r = load.run(c.url, 3, seed=9)
        c.flush()
        spans = by_trace(c.spans())[r[0]["trace_id"]]
    client = next(s for s in spans if s["kind"] == "client")
    leaf = next(s for s in spans if s["service"] == "s1-rust")
    assert 499_000 < leaf["start_us"] - client["start_us"] < 520_000

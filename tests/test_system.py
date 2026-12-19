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

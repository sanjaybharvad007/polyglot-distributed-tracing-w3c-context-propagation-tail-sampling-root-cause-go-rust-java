"""Which traces survive each sampling strategy, and at what storage cost?

The same 2,000 requests (same trace ids, same faults) are sent four times. 4% of traces fail at `notify`
and a different 5% are slowed by 40 ms at `pricing`.
"""
import collections

import common
from tracekit import cluster, load

N = 2000
SLOW_MS = 30


def traffic(url: str, head_percent: int = 100) -> list:
    """Two interleaved streams with different faults; trace ids depend only on the seed, so every run sends the same ones."""
    a = load.run(url, N // 2, threads=2, seed=11, baggage="fault=notify:error:8:0", head_percent=head_percent)
    b = load.run(url, N // 2, threads=2, seed=12, baggage="fault=pricing:latency:10:40", head_percent=head_percent)
    return a + b


def measure(name: str, results: list, c: cluster.Cluster, baseline_spans: int = None) -> dict:
    stats = c.flush(settle=1.0)
    traces = collections.defaultdict(list)
    for s in c.spans():
        traces[s["trace_id"]].append(s)
    errors = {r["trace_id"] for r in results if r["status"] == 500}
    slow = {r["trace_id"] for r in results if r["status"] == 200 and r["ms"] >= SLOW_MS}
    whole = {t for t, spans in traces.items() if len(spans) == 11}
    spans = sum(len(v) for v in traces.values())
    row = {"strategy": name, "requests": len(results), "error_traces": len(errors), "slow_traces": len(slow), "spans_stored": spans,
           "traces_with_any_span": len(traces), "traces_whole": len(whole), "traces_in_pieces": len(traces) - len(whole),
           "error_traces_whole": len(errors & whole), "slow_traces_whole": len(slow & whole),
           "max_buffered_spans_in_collector": stats["max_buffered_spans"], "kept_by_reason": stats["kept_by_reason"]}
    if baseline_spans:
        row["share_of_spans_stored"] = spans / baseline_spans
    row["error_traces_kept_share"] = len(errors & whole) / max(1, len(errors))
    row["slow_traces_kept_share"] = len(slow & whole) / max(1, len(slow))
    print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()}, flush=True)
    return row


def main():
    rows = []
    with cluster.Cluster() as c:
        load.run(c.url, 100, seed=1, head_percent=0)                       # warm up without exporting anything
        rows.append(measure("keep everything", traffic(c.url), c))
    base = rows[0]["spans_stored"]
    rows[0]["share_of_spans_stored"] = 1.0
    with cluster.Cluster() as c:
        load.run(c.url, 100, seed=1, head_percent=0)
        rows.append(measure("head sampling 10%, decided once and propagated", traffic(c.url, head_percent=10), c, base))
    with cluster.Cluster(sampling="independent:10") as c:
        load.run(c.url, 100, seed=1)
        rows.append(measure("10% decided by each service on its own", traffic(c.url), c, base))
    with cluster.Cluster(collector={"mode": "tail", "slow_ms": SLOW_MS, "keep_percent": 3, "idle_ms": 300}) as c:
        load.run(c.url, 100, seed=1, head_percent=0)
        rows.append(measure("tail sampling: errors, slow traces, 3% of the rest", traffic(c.url), c, base))
    common.save("sampling", {"requests": N, "slow_threshold_ms": SLOW_MS, "strategies": rows})


if __name__ == "__main__":
    main()

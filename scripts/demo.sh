#!/usr/bin/env bash
# Start the six services and the collector, send traffic with a fault in one service, and let the traces name it.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x build/collector ] || make build
python3 - <<'PY'
import sys
sys.path.insert(0, ".")
from tracekit import analysis, cluster, load

with cluster.Cluster() as c:
    load.run(c.url, 50, seed=1, head_percent=0)                                   # warm up
    results = load.run(c.url, 200, threads=2, seed=2, baggage="fault=ledger:latency:15:40")
    c.flush()
    spans, con = c.spans(), analysis.connect(c.spans_path)
    slowest = max(results, key=lambda r: r["ms"])
    print("The slowest of 200 requests, as six programs in six languages saw it:\n")
    print(analysis.waterfall([s for s in spans if s["trace_id"] == slowest["trace_id"]]))
    blame = analysis.blame_latency(con)
    print("\nWhich service makes the slow requests slow?")
    print("  ranked by request time:", ", ".join(blame["by_inclusive_time"]))
    print("  ranked by own time:    ", ", ".join(blame["by_self_time"]))
    print("\nWho calls whom (medians, milliseconds):")
    for row in analysis.run(con, "service_graph"):
        print(f"  {row['caller']:>9} -> {row['callee']:<9} calls {row['calls']:4d}  caller waits {row['caller_wait_p50_ms']:6.2f}  callee works {row['callee_work_p50_ms']:6.2f}  gap {row['gap_p50_ms']:5.2f}")
PY

"""Every service's clock is set wrong by a known amount. How well do the traces alone recover the amounts?"""
import random

import common
from tracekit import cluster, load, skew

N = 400


def run(offsets_ms: dict) -> dict:
    with cluster.Cluster(offsets_ms=offsets_ms) as c:
        load.run(c.url, 100, seed=1, head_percent=0)
        load.run(c.url, N, threads=2, seed=2)
        c.flush()
        spans = c.spans()
    before = skew.violations(spans)
    estimated = skew.service_offsets(spans, cluster.ROOT_SERVICE)
    after = skew.violations(skew.correct(spans, estimated))
    edges = skew.edge_offsets(spans)
    rows = []
    for service in cluster.DEFAULT:
        true_ms = offsets_ms.get(service, 0) - offsets_ms.get(cluster.ROOT_SERVICE, 0)
        rows.append({"service": service, "true_offset_ms": true_ms, "estimated_offset_ms": estimated[service] / 1000, "error_ms": estimated[service] / 1000 - true_ms})
    return {"calls": before[1], "callee_outside_caller_before": before[0], "callee_outside_caller_after": after[0], "services": rows,
            "largest_error_ms": max(abs(r["error_ms"]) for r in rows),
            "edges": [{"caller": a, "callee": b, "offset_ms": e["offset_us"] / 1000, "error_bound_ms": e["max_error_us"] / 1000} for (a, b), e in sorted(edges.items())]}


def main():
    rng = random.Random(7)
    offsets = {name: rng.randint(-250, 250) for name in cluster.DEFAULT}
    out = {"requests": N, "injected_offsets_ms": offsets, "skewed": run(offsets), "synchronised": run({})}
    for key in ("skewed", "synchronised"):
        r = out[key]
        print(key, r["callee_outside_caller_before"], "->", r["callee_outside_caller_after"], "of", r["calls"], "largest error", round(r["largest_error_ms"], 3), "ms")
        for row in r["services"]:
            print("   ", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in row.items()})
    common.save("skew", out)


if __name__ == "__main__":
    main()

"""A fault is put into one service at a time. Can the traces say which one, without being told?

Latency: 20% of traces get 40 ms extra in one service. Two rankings are compared: by how much each
service's request time rises in the slow traces (what per-service latency charts show), and by how much
each service's own time rises (its request time minus the time it spent waiting for others).

Errors: 20% of traces fail in one service. Two rankings: by the number of error spans per service, and by
where an error starts (a failed request none of whose own calls failed).
"""
import common
from tracekit import analysis, cluster, load

N = 300


def main():
    services = list(cluster.DEFAULT)
    out = {"requests_per_fault": N, "latency": [], "errors": []}
    with cluster.Cluster() as c:
        load.run(c.url, 100, seed=1, head_percent=0)
        for i, victim in enumerate(services):
            for kind in ("latency", "error"):
                seed = 100 + 2 * i + (kind == "error")
                results = load.run(c.url, N, threads=2, seed=seed, baggage=f"fault={victim}:{kind}:20:40")
                c.flush()
                ids = {r["trace_id"] for r in results}
                con = analysis.connect([s for s in c.spans() if s["trace_id"] in ids])
                if kind == "latency":
                    blame = analysis.blame_latency(con, slow_share=0.2)
                    row = {"fault_in": victim, "rank_by_request_time": blame["by_inclusive_time"].index(victim) + 1, "rank_by_own_time": blame["by_self_time"].index(victim) + 1,
                           "first_by_request_time": blame["by_inclusive_time"][0], "first_by_own_time": blame["by_self_time"][0],
                           "request_time_excess_ms": blame["inclusive_excess_ms"], "own_time_excess_ms": blame["self_excess_ms"]}
                    out["latency"].append(row)
                else:
                    blame = analysis.blame_errors(con)
                    row = {"fault_in": victim, "failed_requests": sum(r["status"] == 500 for r in results),
                           "first_by_error_spans": blame["by_error_spans"][0], "first_by_origin": blame["by_origin"][0],
                           "rank_by_error_spans": blame["by_error_spans"].index(victim) + 1, "rank_by_origin": blame["by_origin"].index(victim) + 1,
                           "services_named_by_origin": len(blame["by_origin"])}
                    out["errors"].append(row)
                print(kind, {k: v for k, v in row.items() if not isinstance(v, dict)}, flush=True)
    out["summary"] = {
        "latency_found_by_request_time": sum(r["rank_by_request_time"] == 1 for r in out["latency"]),
        "latency_found_by_own_time": sum(r["rank_by_own_time"] == 1 for r in out["latency"]),
        "errors_found_by_error_spans": sum(r["rank_by_error_spans"] == 1 for r in out["errors"]),
        "errors_found_by_origin": sum(r["rank_by_origin"] == 1 for r in out["errors"]),
        "faults": len(services),
    }
    print(out["summary"])
    common.save("rootcause", out)


if __name__ == "__main__":
    main()

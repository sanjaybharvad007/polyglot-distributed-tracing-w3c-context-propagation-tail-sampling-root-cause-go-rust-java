"""Does context survive six languages under load, what does a traced hop cost in each language, and what did the traces show about the system itself?"""
import collections

import common
from tracekit import analysis, cluster, langs, load

EXPECTED_SPANS = 11


def integrity() -> dict:
    with cluster.Cluster() as c:
        load.run(c.url, 100, threads=4, seed=1)
        results = load.run(c.url, 3000, threads=4, seed=2)
        stats = c.flush(settle=1.0)
        traces = collections.defaultdict(list)
        for s in c.spans():
            traces[s["trace_id"]].append(s)
        con = analysis.connect(c.spans_path)
        violations = analysis.run(con, "causality_violations")[0]
        whole = analysis.run(con, "completeness")[0]
    sent = {r["trace_id"] for r in results}
    complete = sum(1 for t in sent if len(traces.get(t, [])) == EXPECTED_SPANS)
    return {"requests": len(results), "clients": 4, "succeeded": sum(r["status"] == 200 for r in results), "traces_with_all_11_spans": complete,
            "traces_missing_entirely": sum(1 for t in sent if t not in traces), "collector_whole": whole["whole"], "collector_in_pieces": whole["in_pieces"],
            "calls": violations["calls"], "callee_outside_caller": violations["violations"], "spans_invalid": stats["spans_invalid"],
            "client_p50_ms": common.percentile([r["ms"] for r in results], 50), "client_p95_ms": common.percentile([r["ms"] for r in results], 95)}


def hop_cost() -> dict:
    """Two nodes of one language with no work to do. The request time is then the cost of the node itself."""
    out = {}
    variants = [(lang, lang, []) for lang in langs.LANGUAGES] + [("java, replies not sent at once (as first written)", "java", ["nodelay=0"])]
    for label, lang, extra in variants:
        row = {}
        for mode, tracing in (("tracing_off", False), ("tracing_on", True)):
            services = cluster.chain([lang, lang])
            for spec in services.values():
                spec["extra"] = extra
            with cluster.Cluster(services, work_ms=0, tracing=tracing) as c:
                load.run(c.url, 300, seed=3, with_trace=tracing)                                  # warm up, the JVM above all
                samples = []
                for round_ in range(3):
                    samples += [r["ms"] for r in load.run(c.url, 300, seed=4 + round_, with_trace=tracing)]
                row[mode] = {"p50_ms": common.percentile(samples, 50), "p95_ms": common.percentile(samples, 95)}
        row["added_by_tracing_p50_ms"] = row["tracing_on"]["p50_ms"] - row["tracing_off"]["p50_ms"]
        out[label] = row
        print(label, {k: (round(v, 3) if isinstance(v, float) else {a: round(b, 3) for a, b in v.items()}) for k, v in row.items()}, flush=True)
    return out


def stall() -> dict:
    """The default system with the Python node replying in two writes (as first written) and in one."""
    out = {}
    for label, extra in (("two_writes", ["split_reply=1"]), ("one_write", [])):
        services = {name: dict(spec) for name, spec in cluster.DEFAULT.items()}
        services["orders"]["extra"] = extra
        with cluster.Cluster(services) as c:
            load.run(c.url, 100, seed=5)
            results = load.run(c.url, 400, seed=6)
            c.flush()
            con = analysis.connect(c.spans_path)
            out[label] = {"client_p50_ms": common.percentile([r["ms"] for r in results], 50),
                          "service_graph": analysis.run(con, "service_graph"), "self_time": analysis.run(con, "self_time_by_service")}
    return out


def main():
    common.save("propagation", {"integrity": integrity(), "hop_cost": hop_cost(), "stall": stall()})


if __name__ == "__main__":
    main()

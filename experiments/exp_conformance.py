"""Do six independently written traceparent parsers agree?  (The answer for their first versions is in
results/conformance_first_versions.json, recorded before they were corrected; this script measures the current ones.)"""
import collections

import common
from tracekit import fuzz

N = 100_000


def main():
    headers = fuzz.generate(N, seed=2)
    report = fuzz.compare(headers, fuzz.run_parsers(headers))
    sets = collections.Counter(tuple(sorted(l for l, v in e["verdicts"].items() if v.startswith("ok"))) for e in report["examples"])
    report["accepting_sets"] = [{"accepted_by": list(k), "count": n} for k, n in sets.most_common()]
    report["examples"] = report["examples"][:20]
    report["distinct_headers"] = len(set(headers))
    common.save("conformance", report)


if __name__ == "__main__":
    main()

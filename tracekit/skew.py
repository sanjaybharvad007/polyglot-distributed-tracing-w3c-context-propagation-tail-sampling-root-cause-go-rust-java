"""Estimate and remove clock differences between services from the traces themselves.

Every call is seen twice: the caller records when it sent the request and when the answer came back, and
the callee records when it started and finished. If the two clocks agree, the callee's span lies inside
the caller's. If the time on the wire is the same in both directions, it lies exactly in the middle, so

    offset(callee relative to caller) = midpoint(callee span) - midpoint(caller span)

A single call is noisy, because the two directions are never exactly equal; the median over many calls of
the same pair is taken. The error that remains is half the difference between the two directions, which
the data cannot reveal: at most half of (caller's wait - callee's work).
"""
import statistics


def calls(spans: list) -> list:
    """(caller service, callee service, client span, server span) for every call present from both sides."""
    by_id = {(s["trace_id"], s["span_id"]): s for s in spans}
    out = []
    for s in spans:
        if s["kind"] != "server":
            continue
        parent = by_id.get((s["trace_id"], s["parent_id"]))
        if parent and parent["kind"] == "client":
            out.append((parent["service"], s["service"], parent, s))
    return out


def edge_offsets(spans: list) -> dict:
    """Median offset in microseconds of each callee relative to its caller, with the bound on its error."""
    samples = {}
    for caller, callee, c, s in calls(spans):
        offset = (s["start_us"] + s["end_us"]) / 2 - (c["start_us"] + c["end_us"]) / 2
        slack = ((c["end_us"] - c["start_us"]) - (s["end_us"] - s["start_us"])) / 2
        samples.setdefault((caller, callee), []).append((offset, slack))
    return {edge: {"offset_us": statistics.median(o for o, _ in v), "max_error_us": statistics.median(k for _, k in v), "calls": len(v)} for edge, v in samples.items()}


def service_offsets(spans: list, root: str) -> dict:
    """Offset of every service's clock relative to the root service, by adding up offsets along the call graph."""
    edges = edge_offsets(spans)
    out, frontier = {root: 0.0}, [root]
    while frontier:
        caller = frontier.pop()
        for (a, b), e in edges.items():
            if a == caller and b not in out:
                out[b] = out[a] + e["offset_us"]
                frontier.append(b)
    return out


def correct(spans: list, offsets: dict) -> list:
    """The spans with every timestamp moved onto the root service's clock."""
    out = []
    for s in spans:
        shift = int(round(offsets.get(s["service"], 0.0)))
        out.append({**s, "start_us": s["start_us"] - shift, "end_us": s["end_us"] - shift})
    return out


def violations(spans: list) -> tuple:
    """(calls whose callee span is not inside the caller span, all calls)."""
    all_calls = calls(spans)
    bad = sum(1 for _, _, c, s in all_calls if s["start_us"] < c["start_us"] or s["end_us"] > c["end_us"])
    return bad, len(all_calls)

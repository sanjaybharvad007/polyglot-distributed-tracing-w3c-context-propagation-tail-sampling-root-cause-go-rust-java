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

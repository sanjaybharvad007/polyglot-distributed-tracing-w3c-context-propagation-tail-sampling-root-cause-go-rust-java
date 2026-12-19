"""Trace context, baggage faults and span encoding."""
import re
import secrets
from dataclasses import dataclass

_TRACEPARENT = re.compile(r"([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})(-.*)?", re.DOTALL)


@dataclass
class Context:
    trace_id: str
    span_id: str
    flags: str

    def format(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-{self.flags}"

    @property
    def sampled(self) -> bool:
        return int(self.flags, 16) & 1 == 1


def parse_traceparent(header: str):
    """The context in a traceparent header value, or None if it is not valid."""
    m = _TRACEPARENT.fullmatch(header.strip(" \t"))      # str.strip() with no argument removes far more
    if not m:
        return None
    version, trace_id, span_id, flags, rest = m.groups()
    if version == "ff" or trace_id == "0" * 32 or span_id == "0" * 16:
        return None
    if version == "00" and rest is not None:
        return None
    return Context(trace_id, span_id, flags)


def _random_hex(nbytes: int) -> str:
    while True:
        value = secrets.token_hex(nbytes)
        if value.strip("0"):
            return value


def new_trace_id() -> str:
    return _random_hex(16)


def new_span_id() -> str:
    return _random_hex(8)


@dataclass
class Fault:
    service: str
    kind: str
    percent: int
    millis: int

    def applies(self, service: str, trace_id: str) -> bool:
        return self.service == service and bucket(trace_id) < self.percent


def parse_fault(baggage: str):
    """The `fault` entry of a baggage header (fault=service:kind:percent:millis), or None."""
    for item in baggage.split(","):
        key, found, value = item.strip().partition("=")
        if not found or key != "fault":
            continue
        parts = value.split(":")
        if len(parts) != 4 or parts[1] not in ("latency", "error"):
            return None
        if not (parts[2].isascii() and parts[2].isdigit() and parts[3].isascii() and parts[3].isdigit()):
            return None
        percent, millis = int(parts[2]), int(parts[3])
        if percent > 100:
            return None
        return Fault(parts[0], parts[1], percent, millis)
    return None


def bucket(trace_id: str) -> int:
    """0..99 from the last eight hex characters of the trace id; the same in every language."""
    return int(trace_id[24:32], 16) % 100


def span_json(trace_id, span_id, parent_id, service, kind, peer, start_us, end_us, status) -> str:
    return (f'{{"trace_id":"{trace_id}","span_id":"{span_id}","parent_id":"{parent_id}","service":"{service}","kind":"{kind}",'
            f'"peer":"{peer}","start_us":{start_us},"end_us":{end_us},"status":"{status}"}}')

"""The Python service node.

    python -m tracenode.node parse
    python -m tracenode.node serve name=orders port=9002 work_ms=1 calls=inventory:9003,pricing:9004 collector=9000
"""
import http.client
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import trace


def parse_args(args) -> dict:
    c = {"name": "", "port": 0, "work_ms": 0, "calls": [], "collector": "", "offset_us": 0, "mode": "propagate", "percent": 100, "tracing": True, "split_reply": False}
    for arg in args:
        key, _, value = arg.partition("=")
        if key in ("name", "collector"):
            c[key] = value
        elif key in ("port", "work_ms"):
            c[key] = int(value)
        elif key == "calls":
            c["calls"] = [tuple(item.split(":")) for item in value.split(",") if ":" in item]
        elif key == "offset_ms":
            c["offset_us"] = int(value) * 1000
        elif key == "sampling":
            mode, _, percent = value.partition(":")
            c["mode"], c["percent"] = mode, int(percent or 100)
        elif key == "tracing":
            c["tracing"] = value != "0"
        elif key == "split_reply":                     # Python node only
            c["split_reply"] = value == "1"
    return c


def make_handler(c: dict):
    def now() -> int:
        return time.time_ns() // 1000 + c["offset_us"]

    def export(lines):
        try:
            conn = http.client.HTTPConnection("127.0.0.1", int(c["collector"]), timeout=2)
            conn.request("POST", "/v1/spans", "".join(line + "\n" for line in lines), {"Content-Type": "application/x-ndjson"})
            conn.getresponse().read()
            conn.close()
        except OSError:
            pass

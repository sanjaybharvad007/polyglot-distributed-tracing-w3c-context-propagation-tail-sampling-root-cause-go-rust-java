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

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def reply(self, status: int, body: bytes):
            if c["split_reply"]:
                # How this was first written, and how http.server examples usually look: the headers go out in
                # one write and the body in a second. With Nagle's algorithm on, the second small segment waits
                # for the first to be acknowledged, and the caller's delayed acknowledgement takes about 40 ms.
                # Kept behind a switch because the traces exposed it; see the README.
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                reason = {200: "OK", 404: "Not Found", 500: "Internal Server Error"}[status]
                self.wfile.write(f"HTTP/1.1 {status} {reason}\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
            self.wfile.flush()

        def do_GET(self):
            if self.path == "/health":
                return self.reply(200, b"ok")
            if self.path != "/work":
                return self.reply(404, b"not found")
            parent = trace.parse_traceparent(self.headers.get("traceparent", ""))
            if parent:
                trace_id, parent_id, flags = parent.trace_id, parent.span_id, parent.flags
            else:
                trace_id, parent_id, flags = trace.new_trace_id(), "", "01"
            baggage = self.headers.get("baggage", "")
            server_id, start = trace.new_span_id(), now()
            sampled = int(flags, 16) & 1 == 1
            if c["mode"] == "independent":
                sampled = int(server_id[:8], 16) % 100 < c["percent"]
            fault = trace.parse_fault(baggage)
            hit = fault is not None and fault.applies(c["name"], trace_id)
            time.sleep((c["work_ms"] + (fault.millis if hit and fault.kind == "latency" else 0)) / 1000)
            status, lines = "ok", []
            if hit and fault.kind == "error":
                status = "error"
            else:
                for peer, port in c["calls"]:
                    client_id, client_start, client_status = trace.new_span_id(), now(), "ok"
                    headers = {}
                    if c["tracing"]:
                        headers["traceparent"] = trace.Context(trace_id, client_id, flags).format()
                    if baggage:
                        headers["baggage"] = baggage
                    try:
                        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=10)
                        conn.request("GET", "/work", headers=headers)
                        response = conn.getresponse()
                        response.read()
                        conn.close()
                        if response.status != 200:
                            client_status = "error"
                    except OSError:
                        client_status = "error"
                    if client_status == "error":
                        status = "error"
                    lines.append(trace.span_json(trace_id, client_id, server_id, c["name"], "client", peer, client_start, now(), client_status))
            lines.append(trace.span_json(trace_id, server_id, parent_id, c["name"], "server", "", start, now(), status))
            self.reply(200 if status == "ok" else 500, b"ok" if status == "ok" else b"error")
            if c["tracing"] and sampled and c["collector"]:
                threading.Thread(target=export, args=(lines,), daemon=True).start()

    return Handler


def parse_loop():
    out = []
    for raw in sys.stdin.buffer.read().split(b"\n")[:-1]:
        ctx = trace.parse_traceparent(raw.decode("utf-8", errors="replace"))
        out.append(f"ok {ctx.trace_id} {ctx.span_id} {ctx.flags}" if ctx else "invalid")
    sys.stdout.write("".join(line + "\n" for line in out))


def main(argv):
    if argv[:1] == ["parse"]:
        return parse_loop()
    if argv[:1] != ["serve"]:
        sys.exit("usage: node.py parse | node.py serve name=... port=... [...]")
    c = parse_args(argv[1:])
    server = ThreadingHTTPServer(("127.0.0.1", c["port"]), make_handler(c))
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])

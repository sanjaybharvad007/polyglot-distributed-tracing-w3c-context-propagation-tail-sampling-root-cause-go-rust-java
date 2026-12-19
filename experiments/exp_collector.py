"""How many spans per second does the collector take in, and what does deciding at the end of a trace cost in memory?

The sender is Python, posting ready-made batches of 100 traces (1,100 spans) from two threads, so the
figure is a lower bound: part of the time is the sender's.
"""
import http.client
import json
import random
import subprocess
import tempfile
import threading
import time
import pathlib

import common
from tracekit import cluster, langs

TRACES_PER_BATCH, SPANS_PER_TRACE, BATCHES = 100, 11, 400


def batch(rng: random.Random) -> bytes:
    lines = []
    for _ in range(TRACES_PER_BATCH):
        trace_id = f"{rng.getrandbits(128) or 1:032x}"
        failed = rng.random() < 0.02
        for i in range(SPANS_PER_TRACE):
            lines.append(json.dumps({"trace_id": trace_id, "span_id": f"{rng.getrandbits(64) or 1:016x}", "parent_id": "", "service": f"s{i % 6}", "kind": "server" if i % 2 == 0 else "client",
                                     "peer": "", "start_us": 1_700_000_000_000_000 + i, "end_us": 1_700_000_000_001_000 + i, "status": "error" if failed and i == 3 else "ok"}))
    return ("\n".join(lines) + "\n").encode()


def run(mode: str, batches: list) -> dict:
    port = cluster.free_port()
    out = pathlib.Path(tempfile.mkdtemp(prefix="polytrace-")) / "spans.ndjson"
    args = [str(langs.ROOT / "build" / "collector"), f"port={port}", f"out={out}", f"mode={mode}", "idle_ms=300", "keep_percent=5"]
    process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        cluster.wait_healthy(port)
        position, lock = [0], threading.Lock()

        def worker():
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            while True:
                with lock:
                    i = position[0]
                    position[0] += 1
                if i >= len(batches):
                    return
                conn.request("POST", "/v1/spans", batches[i], {"Content-Type": "application/x-ndjson"})
                conn.getresponse().read()

        began = time.perf_counter()
        pool = [threading.Thread(target=worker) for _ in range(2)]
        for t in pool:
            t.start()
        for t in pool:
            t.join()
        seconds = time.perf_counter() - began
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("POST", "/flush")
        conn.getresponse().read()
        conn.request("GET", "/stats")
        stats = json.loads(conn.getresponse().read())
    finally:
        process.kill()
        process.wait()
    spans = len(batches) * TRACES_PER_BATCH * SPANS_PER_TRACE
    return {"mode": mode, "spans_sent": spans, "seconds": seconds, "spans_per_second": spans / seconds, "spans_received": stats["spans_received"], "spans_written": stats["spans_written"],
            "share_written": stats["spans_written"] / spans, "max_buffered_spans": stats["max_buffered_spans"], "max_buffered_traces": stats["max_buffered_traces"],
            "kept_by_reason": stats["kept_by_reason"], "output_megabytes": out.stat().st_size / 1e6}


def main():
    rng = random.Random(5)
    batches = [batch(rng) for _ in range(BATCHES)]
    rows = [run(mode, batches) for mode in ("all", "tail")]
    for r in rows:
        print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)
    common.save("collector", {"batch_megabytes": len(batches[0]) / 1e6, "runs": rows})


if __name__ == "__main__":
    main()

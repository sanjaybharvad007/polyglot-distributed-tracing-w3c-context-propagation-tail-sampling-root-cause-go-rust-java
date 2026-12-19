"""Send requests into a cluster and remember what was sent, so results can be compared with ground truth."""
import http.client
import random
import threading
import time
import urllib.parse


def new_trace_id(rng: random.Random) -> str:
    return f"{rng.getrandbits(128) or 1:032x}"


def bucket(trace_id: str) -> int:
    """The bucket the services use for faults: last eight hex characters."""
    return int(trace_id[24:32], 16) % 100


def head_bucket(trace_id: str) -> int:
    """The bucket this client uses for head sampling: characters 8..16, so that it is independent of the fault bucket."""
    return int(trace_id[8:16], 16) % 100


def request(url: str, trace_id: str = None, sampled: bool = True, baggage: str = "", span_id: str = "00f067aa0ba902b7", timeout: float = 30.0) -> dict:
    """One GET. With a trace id the request carries a traceparent header, as if a traced client had sent it."""
    u = urllib.parse.urlparse(url)
    headers = {}
    if trace_id:
        headers["traceparent"] = f"00-{trace_id}-{span_id}-{'01' if sampled else '00'}"
    if baggage:
        headers["baggage"] = baggage
    began = time.perf_counter()
    status = 0
    try:
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
        conn.request("GET", u.path, headers=headers)
        response = conn.getresponse()
        response.read()
        status = response.status
        conn.close()
    except (OSError, http.client.HTTPException):
        pass
    return {"trace_id": trace_id, "status": status, "ms": (time.perf_counter() - began) * 1000, "sampled": sampled}


def run(url: str, n: int, threads: int = 1, seed: int = 0, baggage: str = "", head_percent: int = 100, with_trace: bool = True) -> list:
    """n requests from `threads` clients. head_percent < 100 sets the sampled flag on only that share of traces."""
    rng = random.Random(seed)
    ids = [new_trace_id(rng) for _ in range(n)]
    out, lock, position = [None] * n, threading.Lock(), [0]

    def worker():
        while True:
            with lock:
                i = position[0]
                position[0] += 1
            if i >= n:
                return
            out[i] = request(url, ids[i] if with_trace else None, sampled=head_bucket(ids[i]) < head_percent, baggage=baggage)

    pool = [threading.Thread(target=worker) for _ in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    return out

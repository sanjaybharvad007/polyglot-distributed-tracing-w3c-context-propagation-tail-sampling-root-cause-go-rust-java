"""The collector as a real process."""
import json
import subprocess
import time
import urllib.request

import pytest

from tracekit import cluster, langs, load


def span(trace_id, n, status="ok", duration_us=1000, parent=""):
    return {"trace_id": trace_id, "span_id": f"{n + 1:016x}", "parent_id": parent, "service": "svc", "kind": "server", "peer": "",
            "start_us": 1_700_000_000_000_000, "end_us": 1_700_000_000_000_000 + duration_us, "status": status}


def tid(n, bucket):
    return f"{bucket:08x}{n + 1:024x}"          # the collector samples by the first eight hex characters


class Collector:
    def __init__(self, tmp_path, **args):
        self.port, self.out = cluster.free_port(), tmp_path / "spans.ndjson"
        argv = [str(langs.ROOT / "build" / "collector"), f"port={self.port}", f"out={self.out}"] + [f"{k}={v}" for k, v in args.items()]
        self.process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cluster.wait_healthy(self.port)

    def post(self, spans, path="/v1/spans"):
        body = "".join(json.dumps(s) + "\n" for s in spans).encode()
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=body, method="POST")) as r:
            return r.read().decode().strip()

    def stats(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/stats") as r:
            return json.load(r)

    def written(self):
        return [json.loads(l) for l in self.out.read_text().splitlines() if l]


@pytest.fixture
def collector(tmp_path, request):
    c = Collector(tmp_path, **getattr(request, "param", {}))
    yield c
    c.process.kill()
    c.process.wait()

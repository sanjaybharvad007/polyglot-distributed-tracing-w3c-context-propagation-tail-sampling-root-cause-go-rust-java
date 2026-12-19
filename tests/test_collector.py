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


@pytest.mark.parametrize("collector", [{"mode": "tail", "slow_ms": 50, "keep_percent": 10, "idle_ms": 100}], indirect=True)
def test_tail_sampling_keeps_errors_slow_traces_and_a_share_of_the_rest(collector):
    batch = []
    for i in range(100):
        t = tid(i, i)                                         # buckets 0..99
        batch += [span(t, 0), span(t, 1, status="error" if i % 20 == 5 else "ok", duration_us=60_000 if i % 25 == 7 else 1000)]
    assert collector.post(batch) == "200"
    collector.post([], "/flush")
    stats = collector.stats()
    assert stats["kept_by_reason"] == {"error": 5, "slow": 4, "sampled": 8}       # buckets 0..9 except 5 (an error) and 7 (slow)
    assert stats["traces_dropped"] == 83 and stats["spans_written"] == 34
    reasons = {s["trace_id"]: s["keep_reason"] for s in collector.written()}
    assert reasons[tid(5, 5)] == "error" and reasons[tid(7, 7)] == "slow" and reasons[tid(0, 0)] == "sampled"


@pytest.mark.parametrize("collector", [{"mode": "all", "idle_ms": 150}], indirect=True)
def test_traces_are_written_once_they_have_been_quiet(collector):
    collector.post([span(tid(1, 0), 0)])
    time.sleep(0.05)
    assert collector.stats()["buffered_traces"] == 1 and collector.written() == []
    time.sleep(0.3)
    assert collector.stats()["buffered_traces"] == 0 and len(collector.written()) == 1


@pytest.mark.parametrize("collector", [{"mode": "all"}], indirect=True)
def test_bad_input_is_counted_and_does_not_stop_the_collector(collector):
    body = b"not json\n" + json.dumps({**span(tid(1, 0), 0), "trace_id": "XYZ"}).encode() + b"\n" + json.dumps(span(tid(2, 0), 0)).encode() + b"\n"
    with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{collector.port}/v1/spans", data=body, method="POST")) as r:
        assert r.read().strip() == b"1"
    assert collector.stats()["spans_invalid"] == 2
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(f"http://127.0.0.1:{collector.port}/v1/spans")       # GET is not allowed


def test_unknown_arguments_are_refused(tmp_path):
    done = subprocess.run([str(langs.ROOT / "build" / "collector"), "mood=good"], capture_output=True, text=True)
    assert done.returncode == 2 and "unknown argument" in done.stderr
    done = subprocess.run([str(langs.ROOT / "build" / "collector"), "mode=head", f"out={tmp_path / 'x'}"], capture_output=True, text=True)
    assert done.returncode == 2


def test_tail_sampling_end_to_end(tmp_path):
    """Real services, real faults: every failed trace is kept whole, and most healthy ones are dropped."""
    with cluster.Cluster(cluster.chain(["go", "rust", "python"]), collector={"mode": "tail", "keep_percent": 10, "idle_ms": 200}) as c:
        results = load.run(c.url, 150, threads=3, seed=11, baggage="fault=s2-python:error:20:0")
        stats = c.flush()
        spans = c.spans()
    failed = {r["trace_id"] for r in results if r["status"] == 500}
    kept = {}
    for s in spans:
        kept.setdefault(s["trace_id"], []).append(s)
    assert failed and failed <= set(kept)
    assert all(len(kept[t]) == 5 and kept[t][0]["keep_reason"] == "error" for t in failed)
    assert stats["kept_by_reason"]["error"] == len(failed)
    assert stats["traces_dropped"] > 80 and stats["late_spans"] == 0

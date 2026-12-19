"""Start a collector and a set of service nodes as real processes."""
import json
import pathlib
import socket
import subprocess
import tempfile
import time
import urllib.request

from . import langs

# The default system: six services, each in a different language.
#
#   gateway (Go) -> orders (Python) -> inventory (Java)       -> notify (Ruby)
#                                   -> pricing (TypeScript)   -> ledger (Rust)
DEFAULT = {
    "gateway": {"lang": "go", "calls": ["orders"]},
    "orders": {"lang": "python", "calls": ["inventory", "pricing"]},
    "inventory": {"lang": "java", "calls": ["notify"]},
    "pricing": {"lang": "typescript", "calls": ["ledger"]},
    "notify": {"lang": "ruby", "calls": []},
    "ledger": {"lang": "rust", "calls": []},
}
ROOT_SERVICE = "gateway"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_healthy(port: int, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
                if r.status == 200:
                    return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError(f"port {port} did not become healthy")


def chain(languages: list) -> dict:
    """A straight line of services, one per given language: s0 -> s1 -> ..."""
    names = [f"s{i}-{lang}" for i, lang in enumerate(languages)]
    return {name: {"lang": lang, "calls": names[i + 1:i + 2]} for i, (name, lang) in enumerate(zip(names, languages))}


class Cluster:
    def __init__(self, services: dict = None, work_ms: int = 1, collector: dict = None, sampling: str = "propagate:100", tracing: bool = True, offsets_ms: dict = None):
        self.services = {name: dict(spec) for name, spec in (services or DEFAULT).items()}
        self.root = next(iter(self.services))
        for spec in self.services.values():
            spec["port"] = free_port()
            spec.setdefault("work_ms", work_ms)
        self.collector_port = free_port()
        self.collector_args = {"mode": "all", "idle_ms": 300, **(collector or {})}
        self.sampling, self.tracing, self.offsets_ms = sampling, tracing, offsets_ms or {}
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="polytrace-"))
        self.spans_path = self.dir / "spans.ndjson"
        self.processes = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.services[self.root]['port']}/work"

    def node_args(self, name: str) -> list:
        spec = self.services[name]
        calls = ",".join(f"{peer}:{self.services[peer]['port']}" for peer in spec["calls"])
        return ["serve", f"name={name}", f"port={spec['port']}", f"work_ms={spec['work_ms']}", f"calls={calls}", f"collector={self.collector_port}",
                f"offset_ms={self.offsets_ms.get(name, 0)}", f"sampling={self.sampling}", f"tracing={1 if self.tracing else 0}"] + list(spec.get("extra", []))

    def start(self) -> "Cluster":
        collector = langs.ROOT / "build" / "collector"
        if not collector.exists():
            raise OSError(f"{collector} not found: run `make build` first")
        args = [f"port={self.collector_port}", f"out={self.spans_path}"] + [f"{k}={v}" for k, v in self.collector_args.items()]
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        self.processes.append(subprocess.Popen([str(collector)] + args, **quiet))
        for name, spec in self.services.items():
            self.processes.append(subprocess.Popen(langs.COMMANDS[spec["lang"]] + self.node_args(name), env=langs.env(), **quiet))
        wait_healthy(self.collector_port)
        for spec in self.services.values():
            wait_healthy(spec["port"])
        return self

    def stop(self) -> None:
        for p in self.processes:
            if p.poll() is None:
                p.kill()
        for p in self.processes:
            p.wait()
        self.processes = []

    def __enter__(self):
        try:
            return self.start()
        except BaseException:
            self.stop()
            raise

    def __exit__(self, *exc):
        self.stop()

    def flush(self, settle: float = 0.4) -> dict:
        """Wait for exports that are still on their way, decide every buffered trace, return the collector's counters."""
        time.sleep(settle)
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.collector_port}/flush", method="POST")).read()
        return self.stats()

    def stats(self) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.collector_port}/stats") as r:
            return json.load(r)

    def spans(self) -> list:
        if not self.spans_path.exists():
            return []
        return [json.loads(line) for line in self.spans_path.read_text().splitlines() if line]

import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services" / "python"))

from tracekit import langs  # noqa: E402


def pytest_sessionstart(session):
    missing = [p for p in ("tracenode-go", "tracenode-rust", "collector", "java/tracenode/Node.class") if not (ROOT / "build" / p).exists()]
    if missing:
        pytest.exit(f"build/ lacks {missing}: run `make build` before the tests", returncode=2)


def available(lang: str) -> bool:
    return shutil.which(langs.COMMANDS[lang][0]) is not None


def vectors() -> list:
    out = []
    for line in (ROOT / "spec" / "traceparent_vectors.txt").read_text().splitlines():
        fields = line.split(" ")
        if len(fields) < 2 or fields[0].startswith("#"):
            continue
        out.append((fields[0], "" if fields[1] == "-" else bytes.fromhex(fields[1]).decode("utf-8")))
    return out

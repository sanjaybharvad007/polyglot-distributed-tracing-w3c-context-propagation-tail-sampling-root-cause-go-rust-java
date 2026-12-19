"""How to run each language's node. Every node takes the same arguments (spec/SPEC.md)."""
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

COMMANDS = {
    "go": [str(ROOT / "build" / "tracenode-go")],
    "python": ["python3", "-m", "tracenode.node"],
    "java": ["java", "-Xshare:auto", "-cp", str(ROOT / "build" / "java"), "tracenode.Node"],
    "typescript": ["node", str(ROOT / "services" / "typescript" / "src" / "node.ts")],
    "rust": [str(ROOT / "build" / "tracenode-rust")],
    "ruby": ["ruby", str(ROOT / "services" / "ruby" / "node.rb")],
}
LANGUAGES = list(COMMANDS)


def env() -> dict:
    e = dict(os.environ, PYTHONPATH=str(ROOT / "services" / "python"))
    e.pop("JAVA_TOOL_OPTIONS", None)          # keeps the JVM from printing a banner on stderr
    e.pop("_JAVA_OPTIONS", None)
    return e

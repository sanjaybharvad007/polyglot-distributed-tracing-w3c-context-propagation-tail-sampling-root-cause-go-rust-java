"""Run every experiment in turn (about four minutes on two cores). Each writes one file in results/."""
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
for name in ("exp_conformance", "exp_propagation", "exp_sampling", "exp_rootcause", "exp_skew", "exp_collector"):
    print(f"== {name}", flush=True)
    subprocess.run([sys.executable, str(HERE / f"{name}.py")], check=True)

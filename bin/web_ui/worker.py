"""Wait for the parent to own the worker tree, then invoke the unmodified CLI."""
import runpy
import sys
from pathlib import Path

if sys.stdin.buffer.readline()!=b"run\n":
    raise SystemExit(2)
entry=Path(__file__).resolve().parents[1]/"start.py"
sys.argv=[str(entry),"--config",sys.argv[1]]
runpy.run_path(str(entry),run_name="__main__")

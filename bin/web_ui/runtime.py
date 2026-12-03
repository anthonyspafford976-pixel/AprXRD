"""Locate the refinement installation without importing it into the workbench."""
import os
from pathlib import Path
import sys

from library import ROOT, atomic_json, read_json


def workstation_runtime():
    prefix = Path(sys.executable).resolve().parent
    python = prefix / "python.exe" if os.name=="nt" else Path(sys.executable)
    record = ROOT / "local_env.json"
    try:
        old = read_json(record)
    except (OSError, ValueError):
        old = {}
    locations = (prefix/"GSAS-II/GSASII",prefix/"GSASII",prefix.parent/"GSAS-II/GSASII")
    package = next((p for p in locations if (p/"GSASIIscriptable.py").is_file()), None)
    available = bool(package) and os.environ.get("APRXRD_ANALYSIS_ONLY") != "1"
    if available and (old.get("python")!=str(python) or old.get("gsasii")!=str(package)):
        # The refinement entry point validates all imports itself before running.
        atomic_json(record,{"python":str(python),"gsasii":str(package)})
    return dict(python=sys.version.split()[0],gsasii=str(package) if available else "",
                available=available,ready=available)

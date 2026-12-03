"""Run known-phase practical refinement from the project CLI."""
import argparse
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
from start import environment


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern",type=Path,required=True)
    parser.add_argument("--cif",type=Path,action="append",required=True)
    parser.add_argument("--instrument",type=Path)
    parser.add_argument("--radiation")
    parser.add_argument("--mode",choices=["powder","layered"],required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    environment()
    from fit import refine
    from report import failure
    args.output.mkdir(parents=True,exist_ok=False)
    start=time.monotonic()
    try:
        result=refine(args.output.resolve(),args.pattern.resolve(),[p.resolve() for p in args.cif],
                      args.instrument,dict(mode=args.mode,radiation=args.radiation),start)
        return int(not result["native"]["passed"])
    except Exception as exc:
        failure(args.output,str(exc),time.monotonic()-start)
        raise


if __name__=="__main__":
    raise SystemExit(main())

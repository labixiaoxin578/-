#!/usr/bin/env python3
"""Reproduce one actual PDF case; this entry point contains no prepared answer."""
import argparse
import subprocess
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--work", required=True)
    args = ap.parse_args()
    script = Path(__file__).resolve().parents[1] / "scripts" / "run_pipeline.py"
    return subprocess.call([sys.executable, str(script), "--input", args.input, "--case", args.case,
                            "--outdir", args.outdir, "--work", args.work])


if __name__ == "__main__":
    raise SystemExit(main())

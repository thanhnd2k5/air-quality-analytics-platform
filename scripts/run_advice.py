#!/usr/bin/env python3
"""Lời khuyên theo nhóm người + khung giờ an toàn ngày mai (plan v3, appendix ideas 7 and 8).

Built on the H3 predictions (artifacts/classification_v3/horizons/predictions/hNN.parquet);
no model is retrained. Groups, bands, rules and the 21:00 decision time are fixed in
src/advice/constants.py.

Stages:
    thresholds  cut-off per group × horizon on validation (model and two simple baselines)
                -> artifacts/advice/val_cutoffs.{csv,json}
    test        every test origin, per group × horizon, scored once, 5-day block bootstrap
                -> artifacts/advice/test_metrics.csv
    windows     tomorrow's eight 3-hour slots from the 21:00 bulletin, test, vs baselines
                -> artifacts/advice/slots_test.parquet, safe_window_metrics.csv, safe_window_merged.csv
    export      JSON for the API (groups.json, safe_hours/station_NN.json) + slide figure
    all         thresholds, test, windows, export

    python scripts/run_advice.py --stage all
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

STAGES = ("thresholds", "test", "windows", "export", "all")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stage", choices=STAGES, default="all")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:7.1f}s] {msg}", flush=True)

    from src.advice import pipeline

    stages = ("thresholds", "test", "windows", "export") if args.stage == "all" else (args.stage,)
    for stage in stages:
        result = getattr(pipeline, f"run_{stage}")(log)
        log(f"stage {stage} done: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

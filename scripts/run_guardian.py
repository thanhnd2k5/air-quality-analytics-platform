#!/usr/bin/env python3
"""Người gác dữ liệu (Data Guardian) on top of the H1 sensor-fault monitor.

Stages:
    severity  old t+1 model on raw vs substituted input at every causal alarm
              hour 2013-2016 -> artifacts/quality/guardian/severity.parquet,
              severity_counts.csv
    notify    one Vietnamese notification per causal alarm episode (+ "Nâng mức"
              follow-ups) -> notifications.parquet / notifications.json
    simulate  three seeded faults injected into 18-21/12/2016, the real H1
              detectors rerun on them -> simulation_*.parquet, simulation.json
    figures   slide figures -> artifacts/quality/guardian/figures/
    all       severity, notify, simulate, figures

Sending is OFF by default. ``--send`` sends the selected notifications by
e-mail and/or Telegram (credentials from environment variables only, see
src/quality/guardian_send.py); ``--dry-run`` prints what would be sent.
``--min-severity`` (default Nghiêm trọng) and ``--start`` / ``--end`` pick the
notifications, e.g. only the 20/12/2016 case:

    python scripts/run_guardian.py --stage all
    python scripts/run_guardian.py --dry-run --start "2016-12-20 00:00" --end "2016-12-20 23:00"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from src.quality.severity import GUARDIAN_OUT, LEVELS  # noqa: E402

STAGES = ("severity", "notify", "simulate", "figures", "all")


def _json_default(o):
    import numpy as np
    import pandas as pd

    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if o is pd.NaT:
        return None
    if isinstance(o, pd.Timestamp):
        return str(o)
    raise TypeError(type(o))


def merge_report(section: str, payload: dict) -> None:
    path = GUARDIAN_OUT / "guardian_report.json"
    report = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    report[section] = payload
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=_json_default) + "\n", encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stage", choices=STAGES, default=None,
                   help="default: all, or no stage when only --send / --dry-run is given")
    p.add_argument("--send", action="store_true", help="really send (e-mail / Telegram from env vars); off by default")
    p.add_argument("--dry-run", action="store_true", help="print what would be sent, send nothing")
    p.add_argument("--min-severity", choices=LEVELS, default=LEVELS[0],
                   help="lowest level to send (default Nghiêm trọng)")
    p.add_argument("--start", default=None, help="first issue hour to send, e.g. '2016-12-20 00:00'")
    p.add_argument("--end", default=None, help="last issue hour to send (inclusive)")
    p.add_argument("--scenario", choices=("real", "simulation"), default="real", help="which notifications to send")
    p.add_argument("--limit", type=int, default=20, help="send at most this many messages")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if args.send and args.dry_run:
        print("--send and --dry-run exclude each other", file=sys.stderr)
        return 2
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:7.1f}s] {msg}", flush=True)

    GUARDIAN_OUT.mkdir(parents=True, exist_ok=True)
    stage_arg = args.stage or ("none" if (args.send or args.dry_run) else "all")
    stages = {"all": ("severity", "notify", "simulate", "figures"), "none": ()}.get(stage_arg, (stage_arg,))
    for stage in stages:
        if stage == "severity":
            from src.quality.severity import run_severity

            merge_report("severity", run_severity(log))
        elif stage == "notify":
            from src.quality.guardian import run_notify

            merge_report("notify", run_notify(log))
        elif stage == "simulate":
            from src.quality.guardian_sim import run_simulate

            merge_report("simulate", run_simulate(log))
        elif stage == "figures":
            from src.quality.guardian_figures import run_figures

            run_figures(log)
        log(f"stage {stage} done")

    if args.send or args.dry_run:
        from src.quality.guardian_send import run_send

        return run_send(
            scenario=args.scenario,
            min_severity=args.min_severity,
            start=args.start,
            end=args.end,
            limit=args.limit,
            dry_run=not args.send,
            log=log,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

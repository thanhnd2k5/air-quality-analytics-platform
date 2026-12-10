#!/usr/bin/env python3
"""GEFSv12 reforecast (control c00, 00 UTC) at the 12 Beijing stations.

--estimate  reads the S3 listing and .idx of a few sample runs, and writes
            artifacts/weather_forecast/volume_estimate.json (a few KB of traffic).
--fetch     downloads only the needed messages by HTTP Range for each run in
            [--start, --end], extracts the nearest grid point of each station
            and appends to data/external/gefs/beijing_points.parquet. It refuses
            to start when the estimate exceeds --max-gb (default 5, the
            go/no-go budget in artifacts/weather_forecast/decision_note.md).

Decision on 2026-12-10: DEFER (≈177 GB for 2013-03..2016-12). See the note.

Examples:
    python scripts/fetch_gefs_reforecast.py --estimate
    python scripts/fetch_gefs_reforecast.py --fetch --start 2016-01-15 --end 2016-01-15 \
        --variables t2m_k u10_m_s --max-lead 24 --out data/external/gefs/smoke_beijing_points.parquet
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.weather_forecast.gefs import (  # noqa: E402
    LEAD_STEP_H,
    MAX_LEAD_H,
    VARIABLE_BY_NAME,
    VARIABLES,
    download_ranges,
    extract_points,
    n_runs,
    run_plan,
)

STATIONS = ROOT / "data" / "raw" / "reference" / "stations.csv"
GRIB_DIR = ROOT / "data" / "external" / "gefs" / "grib"
POINTS = ROOT / "data" / "external" / "gefs" / "beijing_points.parquet"
ESTIMATE_JSON = ROOT / "artifacts" / "weather_forecast" / "volume_estimate.json"
SAMPLE_RUNS = (date(2013, 3, 1), date(2014, 7, 15), date(2015, 10, 15), date(2016, 1, 15))
FIRST_ORIGIN = "2013-03-01 00:00:00"
LAST_ORIGIN = "2016-12-31 23:00:00"
BUDGET_GB = 5.0
BUDGET_HOURS = 1.5
# Measured here on 2026-12-10: one 18.0 MB range in 31.6 s; 8 parallel 2 MB ranges, 16 MB in 6.1 s.
THROUGHPUT_MB_S = {"single_stream": 0.57, "eight_streams": 2.6}


def _estimate(variables, max_lead: int, step: int, first: str, last: str) -> dict:
    per_sample = []
    for issue in SAMPLE_RUNS:
        plan = run_plan(issue, variables, max_lead, step)
        per_sample.append({"issue": issue.isoformat(), **{r.variable: int(r.bytes) for r in plan.itertuples()}})
    frame = pd.DataFrame(per_sample).set_index("issue")
    mean_bytes = frame.mean()
    runs = n_runs(first, last, max_lead)
    per_run = float(mean_bytes.sum())
    total = per_run * runs
    hours = {k: total / 1e6 / v / 3600 for k, v in THROUGHPUT_MB_S.items()}
    go = total / 1e9 <= BUDGET_GB and hours["eight_streams"] <= BUDGET_HOURS
    core = [v for v in ("t2m_k", "u10_m_s", "v10_m_s") if v in mean_bytes.index]
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "origins": [first, last],
        "runs_needed": runs,
        "max_lead_h": max_lead,
        "lead_step_h": step,
        "variables": list(mean_bytes.index),
        "sample_runs_bytes": per_sample,
        "mean_mb_per_run_by_variable": {k: round(v / 1e6, 2) for k, v in mean_bytes.items()},
        "mb_per_run": round(per_run / 1e6, 1),
        "total_gb": round(total / 1e9, 1),
        "core_t2m_u10_v10_total_gb": round(float(mean_bytes[core].sum()) * runs / 1e9, 1) if core else None,
        "hours_at_throughput": {k: round(v, 1) for k, v in hours.items()},
        "throughput_mb_s": THROUGHPUT_MB_S,
        "budget": {"gb": BUDGET_GB, "hours": BUDGET_HOURS},
        "decision": "GO" if go else "DEFER",
    }


def _fetch(args, variables) -> int:
    first = f"{args.start} 00:00:00"
    last = f"{args.end} 23:00:00"
    days = pd.date_range(args.start, args.end, freq="D")
    plan0 = run_plan(days[0].date(), variables, args.max_lead, LEAD_STEP_H)
    est_gb = float(plan0["bytes"].sum()) * len(days) / 1e9
    if est_gb > args.max_gb:
        print(json.dumps({"status": "refused", "estimate_gb": round(est_gb, 2), "max_gb": args.max_gb}))
        return 2
    stations = pd.read_csv(STATIONS)[["station_name", "latitude", "longitude"]]
    out_path: Path = args.out
    existing = pd.read_parquet(out_path) if out_path.is_file() else None
    pieces = []
    started = time.time()
    moved = 0
    for day in days:
        plan = plan0 if day == days[0] else run_plan(day.date(), variables, args.max_lead, LEAD_STEP_H)
        for row in plan.itertuples():
            var = VARIABLE_BY_NAME[row.variable]
            dest = GRIB_DIR / f"{day:%Y%m%d}" / f"{var.file_var}_{var.grib_short}_le{args.max_lead}h.grib2"
            moved += download_ranges(row.url, row.ranges, dest)
            pieces.append(extract_points(dest, var, stations))
            if not args.keep_grib:
                dest.unlink()
    points = pd.concat(pieces, ignore_index=True)
    if existing is not None:
        points = pd.concat([existing, points], ignore_index=True).drop_duplicates(
            ["station_name", "variable", "issue_time_utc", "lead_h"], keep="last"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    points.to_parquet(out_path, index=False)
    print(json.dumps({
        "status": "ok", "runs": len(days), "mb_downloaded": round(moved / 1e6, 1),
        "seconds": round(time.time() - started, 1), "rows": len(points), "out": str(out_path),
    }))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="GEFSv12 reforecast points for the 12 Beijing stations")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--estimate", action="store_true")
    mode.add_argument("--fetch", action="store_true")
    parser.add_argument("--variables", nargs="+", default=[v.name for v in VARIABLES], choices=list(VARIABLE_BY_NAME))
    parser.add_argument("--max-lead", type=int, default=MAX_LEAD_H)
    parser.add_argument("--start", default=None, help="first run date YYYY-MM-DD (fetch)")
    parser.add_argument("--end", default=None, help="last run date YYYY-MM-DD (fetch)")
    parser.add_argument("--max-gb", type=float, default=BUDGET_GB)
    parser.add_argument("--out", type=Path, default=POINTS)
    parser.add_argument("--keep-grib", action="store_true")
    args = parser.parse_args()
    variables = [VARIABLE_BY_NAME[v] for v in args.variables]

    if args.estimate:
        result = _estimate(variables, args.max_lead, LEAD_STEP_H, FIRST_ORIGIN, LAST_ORIGIN)
        ESTIMATE_JSON.parent.mkdir(parents=True, exist_ok=True)
        ESTIMATE_JSON.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps({k: result[k] for k in ("runs_needed", "mb_per_run", "total_gb", "hours_at_throughput", "decision")}))
        return 0
    if not (args.start and args.end):
        parser.error("--fetch needs --start and --end")
    return _fetch(args, variables)


if __name__ == "__main__":
    sys.exit(main())

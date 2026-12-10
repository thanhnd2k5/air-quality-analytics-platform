#!/usr/bin/env python3
"""H3a: fetch hourly weather at the sentinel points outside Beijing.

One Open-Meteo archive call per point, 2013-03-01 → 2017-02-28, local time
Asia/Shanghai. Calls run one after another with retry and backoff. Each raw
response is cached under data/external/regional/raw/, so a rerun reads the
cache and makes no request. Only coordinates, dates and variable names are
sent.

Outputs:
    data/external/regional/regional_weather.parquet   (long: point × hour)
    artifacts/regional/coverage_by_point.csv           (missing-hour rates)
    artifacts/regional/fetch_meta.json

Example:
    .venv\\Scripts\\python.exe scripts/fetch_regional_weather.py
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ingestion.openmeteo_client import fetch_historical_weather, hourly_to_records  # noqa: E402
from src.regional.constants import (  # noqa: E402
    FETCH_END,
    FETCH_START,
    FETCH_TIMEZONE,
    CONTROL_POINT,
    HOURLY_VARIABLES,
    SENTINEL_POINTS,
)

FETCH_POINTS = (*SENTINEL_POINTS, CONTROL_POINT)
from src.forecasting.constants import ML_END, ML_START  # noqa: E402
from src.regional.features import BJ_PRESSURE, BJ_TEMPERATURE, load_beijing_reference  # noqa: E402

EXTERNAL = ROOT / "data" / "external" / "regional"
RAW_CACHE = EXTERNAL / "raw"
PARQUET = EXTERNAL / "regional_weather.parquet"
ARTIFACTS = ROOT / "artifacts" / "regional"

MAX_ATTEMPTS = 5
BACKOFF_S = (10, 30, 60, 120)
PAUSE_BETWEEN_CALLS_S = 2.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _fetch_point(point, *, refresh: bool) -> tuple[dict, dict, bool]:
    """Return (payload, meta, fetched_now)."""
    cache = RAW_CACHE / f"{point.code}.json"
    if cache.is_file() and not refresh:
        blob = json.loads(cache.read_text(encoding="utf-8"))
        return blob["payload"], blob["meta"], False
    last_error: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            result = fetch_historical_weather(
                station=point.name,
                latitude=point.latitude,
                longitude=point.longitude,
                start_date=FETCH_START,
                end_date=FETCH_END,
                hourly=HOURLY_VARIABLES,
                timezone=FETCH_TIMEZONE,
                timeout_s=180.0,
            )
        except RuntimeError as exc:
            last_error = exc
            if attempt == MAX_ATTEMPTS:
                break
            wait = BACKOFF_S[min(attempt - 1, len(BACKOFF_S) - 1)]
            print(f"  attempt {attempt} failed ({str(exc)[:120]}); retry in {wait}s")
            time.sleep(wait)
            continue
        RAW_CACHE.mkdir(parents=True, exist_ok=True)
        blob = {"payload": result.payload, "meta": result.meta.to_dict()}
        cache.write_text(json.dumps(blob), encoding="utf-8")
        return result.payload, blob["meta"], True
    raise RuntimeError(f"{point.name}: all {MAX_ATTEMPTS} attempts failed: {last_error}")


def _coverage(frame: pd.DataFrame, expected_index: pd.DatetimeIndex) -> pd.DataFrame:
    rows = []
    n_expected = len(expected_index)
    for point in FETCH_POINTS:
        sub = frame[frame["point_code"] == point.code].set_index("event_time_local")
        sub = sub.reindex(expected_index)
        row = {
            "point_code": point.code,
            "point_name": point.name,
            "point_name_vi": point.name_vi,
            "ring": point.ring,
            "optional": point.optional,
            "latitude": point.latitude,
            "longitude": point.longitude,
            "distance_km": round(point.distance_km, 1),
            "bearing_deg": round(point.bearing_deg, 1),
            "role": point.role,
            "hours_expected": n_expected,
            "hours_returned": int(frame["point_code"].eq(point.code).sum()),
        }
        for var in HOURLY_VARIABLES:
            row[f"missing_rate_{var}"] = round(float(sub[var].isna().mean()), 6)
        row["missing_rate_any_var"] = round(float(sub[list(HOURLY_VARIABLES)].isna().any(axis=1).mean()), 6)
        rows.append(row)
    return pd.DataFrame(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="ignore the raw cache and refetch")
    args = parser.parse_args()

    t0 = time.perf_counter()
    frames = []
    metas = []
    fetched = 0
    for i, point in enumerate(FETCH_POINTS, start=1):
        print(f"[{i}/{len(FETCH_POINTS)}] {point.name} ({point.ring}) ...")
        payload, meta, fetched_now = _fetch_point(point, refresh=args.refresh)
        if fetched_now:
            fetched += 1
            if i < len(FETCH_POINTS):
                time.sleep(PAUSE_BETWEEN_CALLS_S)
        records = pd.DataFrame(hourly_to_records(payload))
        if records.empty:
            raise RuntimeError(f"{point.name}: empty hourly block")
        missing_vars = [v for v in HOURLY_VARIABLES if v not in records.columns]
        if missing_vars:
            raise RuntimeError(f"{point.name}: archive did not return {missing_vars}")
        # Local wall-clock hour (Asia/Shanghai has no DST since 1991), kept naive
        # to match event_time_local in the feature matrix.
        records["event_time_local"] = pd.to_datetime(records.pop("time"))
        records.insert(0, "point_code", point.code)
        for var in HOURLY_VARIABLES:
            records[var] = pd.to_numeric(records[var], errors="coerce").astype(float)
        frames.append(records[["point_code", "event_time_local", *HOURLY_VARIABLES]])
        metas.append(
            {
                "point_code": point.code,
                "returned_latitude": meta.get("returned_latitude"),
                "returned_longitude": meta.get("returned_longitude"),
                "timezone": meta.get("timezone"),
                "units": meta.get("units"),
                "request_time": meta.get("request_time"),
            }
        )

    frame = pd.concat(frames, ignore_index=True)
    dup = frame.duplicated(["point_code", "event_time_local"]).sum()
    if dup:
        raise RuntimeError(f"{dup} duplicate point-hours")
    frame = frame.sort_values(["point_code", "event_time_local"]).reset_index(drop=True)
    EXTERNAL.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(PARQUET, index=False)

    expected = pd.date_range(f"{FETCH_START} 00:00", f"{FETCH_END} 23:00", freq="h")
    coverage = _coverage(frame, expected)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    coverage.to_csv(ARTIFACTS / "coverage_by_point.csv", index=False)
    (ARTIFACTS / "fetch_meta.json").write_text(
        json.dumps(
            {
                "generated_at": _utc_now(),
                "source": "Open-Meteo historical archive (ERA5 family reanalysis)",
                "start_date": FETCH_START,
                "end_date": FETCH_END,
                "timezone": FETCH_TIMEZONE,
                "hourly_variables": list(HOURLY_VARIABLES),
                "points": metas,
                "rows": int(len(frame)),
                "requests_made_this_run": fetched,
                "parquet": str(PARQUET.relative_to(ROOT)).replace("\\", "/"),
                "run_seconds": round(time.perf_counter() - t0, 1),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # Beijing reference for the NW-minus-Beijing differences (UCI station weather).
    bj = load_beijing_reference().set_index("event_time_local")
    ml_hours = pd.date_range(ML_START, ML_END, freq="h")
    bj = bj.reindex(ml_hours)
    bj_cov = {
        "source": "UCI PRSA station weather (TEMP, PRES), hourly mean over the 12 stations present",
        "window": [ML_START, ML_END],
        "hours_expected": len(ml_hours),
        "missing_rate_pressure": round(float(bj[BJ_PRESSURE].isna().mean()), 6),
        "missing_rate_temperature": round(float(bj[BJ_TEMPERATURE].isna().mean()), 6),
        "hours_missing_pressure": int(bj[BJ_PRESSURE].isna().sum()),
    }
    (ARTIFACTS / "coverage_beijing_reference.json").write_text(json.dumps(bj_cov, indent=2), encoding="utf-8")
    print(bj_cov)
    print(coverage[["point_code", "ring", "hours_returned", "missing_rate_any_var"]].to_string(index=False))
    print(f"Wrote {PARQUET} ({len(frame)} rows); {fetched} requests this run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

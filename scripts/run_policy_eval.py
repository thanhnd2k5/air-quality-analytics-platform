#!/usr/bin/env python3
"""Run 5-year (2013-2017) Weather-Normalized Policy Evaluation & Counterfactual Analysis.

Usage:
    py -3 scripts/run_policy_eval.py
    py -3 scripts/run_policy_eval.py --load-staging
    py -3 scripts/run_policy_eval.py --force-refresh
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from scripts.download_bmemc_2017 import ensure_bmemc_files  # noqa: E402
from src.policy_eval.audit import (  # noqa: E402
    build_annual_audit,
    build_heating_season_audit,
    build_monthly_trends,
    build_station_audit,
)
from src.policy_eval.constants import POLLUTANTS, POLLUTANT_LABELS  # noqa: E402
from src.policy_eval.counterfactual import compute_whatif_matrix  # noqa: E402
from src.policy_eval.extract import (  # noqa: E402
    build_panel_5y,
    load_edgar_station_monthly,
    load_hysplit_and_meic,
)
from src.policy_eval.normalize import (  # noqa: E402
    PollutantRunResult,
    build_weather_pools,
    run_pollutant_normalization,
)
from src.policy_eval.persist import load_policy_eval_to_staging, save_artifacts  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force-refresh", action="store_true", help="Rebuild Open-Meteo/BMEMC/panel caches")
    parser.add_argument("--load-staging", action="store_true", help="Also load outputs into PostgreSQL staging")
    parser.add_argument("--scratch-dir", type=Path, default=None, help="Optional scratch cache dir for BMEMC files")
    args = parser.parse_args()

    t_all = time.time()
    print("[1/5] Ensuring BMEMC 2013-2017 + HYSPLIT/MEIC source files...")
    ensure_bmemc_files(scratch_dir=args.scratch_dir)

    print("[2/5] Building 5-year unified multi-source panel (UCI + BMEMC 2017 + Open-Meteo PBL + HYSPLIT)...")
    base = build_panel_5y(force_refresh=args.force_refresh)
    edgar_station = load_edgar_station_monthly()
    _, meic_monthly = load_hysplit_and_meic()

    print("[3/5] Pre-indexing meteorological resampling pools (Seasonal ±14d & Full-Year Stratified)...")
    met_mat, full_X_mat, seasonal_map, full_station_pool = build_weather_pools(base)

    print("[4/5] Running 14-day block CV ablation (M0/M1/M2) & Weather Normalization for 6 pollutants...")
    results: list[PollutantRunResult] = []
    whatif_frames = []
    for col in POLLUTANTS:
        label = POLLUTANT_LABELS[col]
        t0 = time.time()
        res = run_pollutant_normalization(base, col, met_mat, full_X_mat, seasonal_map, full_station_pool)
        results.append(res)
        cv = res.cv_ablation
        print(
            f"  {label:<5} M0 R2={cv['m0_surface_weather']['oof_r2']:.3f} -> "
            f"M1(+PBL) R2={cv['m1_plus_openmeteo_pbl_24h']['oof_r2']:.3f} -> "
            f"M2(+HYSPLIT) R2={cv['m2_plus_hysplit_cluster']['oof_r2']:.3f} | "
            f"Theil-Sen={res.theil_sen_annual['slope_per_year']:+.2f}/yr  [{time.time() - t0:.1f}s]"
        )
        if label in ("PM2.5", "SO2", "NO2", "O3"):
            whatif_frames.append(compute_whatif_matrix(base, col, res.full_model))

    print("[5/5] Building audit tables, figures, and locked artifacts...")
    monthly_df = build_monthly_trends(results, edgar_station, meic_monthly)
    annual_df = build_annual_audit(results, edgar_station, meic_monthly)
    heating_df = build_heating_season_audit(results)
    station_df = build_station_audit(results, edgar_station)
    whatif_df = (
        __import__("pandas").concat(whatif_frames, ignore_index=True)
        if whatif_frames
        else __import__("pandas").DataFrame()
    )

    lock = save_artifacts(
        results,
        monthly_df,
        annual_df,
        heating_df,
        station_df,
        whatif_df,
        elapsed_seconds=time.time() - t_all,
    )
    print("\n=== 2013 -> 2017 Weather-Normalized Policy Scorecard ===")
    for p, sc in lock["scorecard_2013_2017"].items():
        print(
            f"  {p:<5}: obs {sc['observed_2013']:6.1f} -> {sc['observed_2017']:6.1f} ({sc['obs_pct_change_2013_2017']:+5.1f}%) | "
            f"norm {sc['norm_2013']:6.1f} -> {sc['norm_2017']:6.1f} ({sc['norm_pct_change_2013_2017']:+5.1f}%) | "
            f"Theil-Sen {sc['theil_sen_slope_per_year']:+6.2f}/yr"
        )

    if args.load_staging:
        loaded = load_policy_eval_to_staging()
        print("Loaded PostgreSQL staging tables:", loaded)

    print(f"Done in {time.time() - t_all:.1f}s -> artifacts/policy_eval/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Reconcile mart.mart_policy_* tables against locked artifacts/policy_eval/ files."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from src.eda.db import fetch_dicts  # noqa: E402
from src.policy_eval.persist import (  # noqa: E402
    ANNUAL_PATH,
    LOCK_PATH,
    MONTHLY_PATH,
    STATION_PATH,
    WHATIF_PATH,
)

OUT = ROOT / "artifacts" / "policy_eval" / "mart_policy_checks.json"


def main() -> int:
    issues: list[str] = []
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))

    checks = [
        ("mart.mart_policy_monthly_trends", len(pd.read_parquet(MONTHLY_PATH))),
        ("mart.mart_policy_annual_audit", len(pd.read_csv(ANNUAL_PATH))),
        ("mart.mart_policy_station_audit", len(pd.read_csv(STATION_PATH))),
        ("mart.mart_policy_whatif_matrix", len(pd.read_csv(WHATIF_PATH))),
    ]
    counts: dict[str, dict[str, int]] = {}
    for tbl, exp_n in checks:
        got = int(fetch_dicts(f"select count(*)::bigint as n from {tbl}")[0]["n"])
        counts[tbl] = {"mart": got, "expected": exp_n}
        if got != exp_n:
            issues.append(f"{tbl}: mart={got} != expected={exp_n}")

    # Spot-check 2017 normalized PM2.5 & SO2 match lock JSON
    rows = fetch_dicts(
        """
        select pollutant, observed, norm_seasonal, norm_pct_vs_2013
        from mart.mart_policy_annual_audit
        where year = 2017
        """
    )
    by_pol = {r["pollutant"]: r for r in rows}
    for pol in ("PM2.5", "SO2", "NO2", "O3"):
        sc = lock["scorecard_2013_2017"][pol]
        got = by_pol.get(pol)
        if not got:
            issues.append(f"missing {pol} in mart_policy_annual_audit")
            continue
        if abs(float(got["norm_seasonal"]) - sc["norm_2017"]) > 0.05:
            issues.append(f"{pol} 2017 norm mismatch: mart={got['norm_seasonal']} vs lock={sc['norm_2017']}")

    report = {
        "ok": not issues,
        "counts": counts,
        "issues": issues,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(OUT), **report}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

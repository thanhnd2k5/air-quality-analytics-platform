#!/usr/bin/env python3
"""Compare mart.mart_episode_end_v3 to the H3b artifacts.

Rebuilt from the warehouse rows, these must equal the modelling run:

- row counts (episode hours, short-run hours, episodes, hours with an observed end) vs
  artifacts/classification_v3/episode_end/predictions.parquet;
- test point scores of the main model (C-index, IPCW Brier 6/12/24 h, median absolute error,
  share within ±3 h), station episodes and city-wide episodes, and the Kaplan–Meier median
  absolute error / ±3 h share, vs metrics.json. The censoring curve comes from the model bundle.

Writes artifacts/classification_v3/episode_end/mart_checks.json; exits 1 on any mismatch.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

import src.classification.episode_end as ee  # noqa: E402
from src.eda.db import fetch_dicts  # noqa: E402

MART = "mart.mart_episode_end_v3"
DIR = ROOT / "artifacts" / "classification_v3" / "episode_end"
OUT = DIR / "mart_checks.json"
BUNDLE = ROOT / "models" / "pm25_episode_end_v3" / "bundle.joblib"
TOL = 1e-6


class Checks:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def eq(self, name: str, got, want, tol: float = TOL) -> None:
        if isinstance(want, float) or isinstance(got, float):
            ok = (np.isnan(got) and np.isnan(want)) or abs(float(got) - float(want)) <= tol
        else:
            ok = got == want
        self.items.append({"check": name, "mart": got, "artifact": want, "ok": bool(ok)})


def main() -> int:
    c = Checks()
    mart = pd.DataFrame(fetch_dicts(f"select * from {MART}"))
    pred = pd.read_parquet(DIR / "predictions.parquet")
    pred = pred.loc[pred["split"] == "test"]
    metrics = json.loads((DIR / "metrics.json").read_text(encoding="utf-8"))
    main_model = metrics["main_model"]
    g = joblib.load(BUNDLE)["censoring_curve"]

    ep = mart.loc[mart["in_episode"].astype(bool)].copy()
    p_ep = pred.loc[pred["in_episode"].astype(bool)]
    c.eq("rows", len(mart), len(pred))
    c.eq("episode hours", len(ep), len(p_ep))
    c.eq("short-run hours", int((~mart["in_episode"].astype(bool)).sum()), int((~pred["in_episode"].astype(bool)).sum()))
    c.eq("episodes", int(ep["episode_id"].nunique()), int(metrics["test"]["station"]["n_units"]))
    c.eq("hours with an observed end", int(ep["end_observed"].astype(bool).sum()),
         int(metrics["test"]["station"]["n_rows_end_observed"]))
    c.eq("city-wide episodes", int(ep["city_episode_id"].dropna().nunique()), int(metrics["test"]["city"]["n_units"]))

    ep["event"] = ep["end_observed"].astype(bool).astype(int)
    ep["time_h"] = np.where(ep["event"] == 1, ep["actual_remaining_h"], ep["known_ongoing_h"]).astype(int)
    ep["remaining_h"] = pd.to_numeric(ep["actual_remaining_h"], errors="coerce").astype(float)
    ep = ep.reset_index(drop=True)
    knots = ep[[f"p_end_{h}h" for h in ee.HORIZONS]].to_numpy(dtype=float)
    model_pred = {"p_knots": knots, "pred_median_h": ep["pred_median_h"].to_numpy(dtype=float)}
    km_pred = {"p_knots": knots, "pred_median_h": ep["km_median_h"].to_numpy(dtype=float)}
    for level, unit in (("station", "episode_id"), ("city", "city_episode_id")):
        got = ee.point_scores(ep, model_pred, g, unit)
        want = metrics["test"][level]["models"][main_model]
        for m in ("c_index", "brier_6h", "brier_12h", "brier_24h", "median_abs_error_h", "within_3h"):
            c.eq(f"{level} {main_model} {m}", got[m], float(want[m]["point"]))
        km_got = ee.point_scores(ep, km_pred, g, unit)
        km_want = metrics["test"][level]["models"]["km"]
        for m in ("median_abs_error_h", "within_3h"):
            c.eq(f"{level} km {m}", km_got[m], float(km_want[m]["point"]))

    issues = [i["check"] for i in c.items if not i["ok"]]
    report = {"ok": not issues, "mart": MART, "checks": c.items, "issues": issues}
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=float) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(OUT), "ok": report["ok"], "n_checks": len(c.items), "issues": issues}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

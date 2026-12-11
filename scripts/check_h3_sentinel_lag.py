#!/usr/bin/env python3
"""Validation-only staleness check for the H3 sentinel group (not used for any decision).

The sentinel weather is ERA5 reanalysis: the value at hour t is fitted with observations
from an assimilation window that can close up to ~12 h after t. A real-time system would
only have an analysis that is a few hours old. This refits the +h model (HistGB, decision
alpha 0.5) with the sentinel and Beijing-reference series read k hours earlier, scores
validation (2016 H1) and reports macro-F1 / quadratic kappa. k < 0 reads the future and is
a positive control for what true leakage looks like. No test row is read.

    python scripts/check_h3_sentinel_lag.py --horizon 24 --lags 0 3 6 12 24 -24
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sklearn.metrics import cohen_kappa_score, f1_score

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification import multi_horizon as mh  # noqa: E402
from src.regional.features import load_beijing_reference, load_regional_weather  # noqa: E402

OUT = ROOT / "artifacts" / "classification_v3" / "horizons" / "sentinel_ablation"
ALPHA = 0.5


def score(df: pd.DataFrame, feats, horizon: int) -> dict[str, float]:
    fr = mh.build_horizon_frame(df, horizon)
    tr, va = fr[fr["split"] == "train"], fr[fr["split"] == "val"]
    y_tr = tr[mh.LEVEL_COL].to_numpy()
    m = mh.fit_model("hist_gradient_boosting", mh.model_matrix(tr, feats), y_tr)
    pred = mh.decide_level(mh.full_proba(m, mh.model_matrix(va, feats)), mh.class_prior(y_tr), ALPHA)
    y = va[mh.LEVEL_COL].to_numpy()
    return {
        "macro_f1": float(f1_score(y, pred, average="macro")),
        "kappa_qw": float(cohen_kappa_score(y, pred, weights="quadratic")),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--horizon", type=int, default=24)
    p.add_argument("--lags", type=int, nargs="+", default=[0, 3, 6, 12, 24, -24])
    args = p.parse_args()
    t0 = time.time()
    base = mh.load_base_frame_from_root(ROOT, mh.FEATURE_SET_BASE)
    reg0 = load_regional_weather(ROOT / mh.DEFAULT_INPUTS["regional"])
    bj0 = load_beijing_reference(ROOT / mh.DEFAULT_INPUTS["raw_uci"])
    res = {"base": score(base, mh.causal_features(mh.FEATURE_SET_BASE), args.horizon), "lags": {}}
    print(f"base: {res['base']}", flush=True)
    for k in args.lags:
        reg, bj = reg0.copy(), bj0.copy()
        reg["event_time_local"] = pd.to_datetime(reg["event_time_local"]) + pd.Timedelta(hours=k)
        bj["event_time_local"] = pd.to_datetime(bj["event_time_local"]) + pd.Timedelta(hours=k)
        df = mh.add_sentinel_features(base, reg, bj)
        res["lags"][str(k)] = score(df, mh.causal_features(mh.FEATURE_SET_SENTINEL), args.horizon)
        print(f"sentinel read {k} h earlier: {res['lags'][str(k)]}", flush=True)
        del df
    g0 = res["lags"].get("0", {}).get("macro_f1")
    if g0 is not None and g0 != res["base"]["macro_f1"]:
        for v in res["lags"].values():
            v["share_of_lag0_macro_f1_gain"] = (v["macro_f1"] - res["base"]["macro_f1"]) / (g0 - res["base"]["macro_f1"])
    out = {
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "split": "val",
        "horizon_h": args.horizon,
        "model": "hist_gradient_boosting",
        "decision_alpha": ALPHA,
        "note": "Diagnostic only, not used for the feature-set decision. Lag k>0 = sentinel and "
        "Beijing-reference series read k hours earlier; k<0 reads the future (positive control).",
        **res,
        "runtime_s": round(time.time() - t0, 1),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"val_lag_sensitivity_h{args.horizon}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

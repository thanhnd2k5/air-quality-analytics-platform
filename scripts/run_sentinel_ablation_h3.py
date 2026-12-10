#!/usr/bin/env python3
"""H3a inside H3 (plan v3 §5–6): the 4-level next-day alert with and without the
sentinel group "Trạm gác ngoài Bắc Kinh", per horizon.

Inputs are two finished runs of scripts/run_classification_v3.py on the same rows and
with the same selection rules, one per feature set (``model_lock.json`` says which):

    base      FEATURE_COLS_V2 + neighbours + upwind + wind direction at t (56 columns)
    sentinel  the same + the H3a group, read at t (188 columns)

Stages (run in this order; ``decide`` never reads a test row):

  decide   validation only. Per horizon: macro-F1, kappa, F1 Đỏ and accuracy on
           "giờ đổi mức" of the chosen raw model, and of the strip each run shows.
           The product set follows mh.FEATURE_SET_RULE (written in code before the
           +sentinel run touched test). Writes sentinel_ablation/decision.json.
  test     paired day-block bootstrap on test of (+sentinel − base) for the raw
           model and for the shown strip, plus (chosen − persistence) copied from
           the chosen run's bootstrap_test.csv. Appends the H3 rows to
           artifacts/regional/ablation_downstream.csv (other tasks' rows are kept).
  promote  only when the decision is +sentinel: the deployed folder
           artifacts/classification_v3/horizons/ becomes the +sentinel run and the
           base run moves to horizons_base/ (models likewise). The horizon curve,
           this ablation and the decision note stay with the deployed folder.

    python scripts/run_sentinel_ablation_h3.py --stage decide
    python scripts/run_sentinel_ablation_h3.py --stage test
    python scripts/run_sentinel_ablation_h3.py --stage promote

Caveat carried into every output: the sentinel weather is ERA5 reanalysis
(Open-Meteo archive). ERA5 assimilates observations in 12-hour windows, so the value
at t is partly informed by observations a few hours after t. Gains are an upper
bound for a real-time system.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification import multi_horizon as mh  # noqa: E402

V3 = ROOT / "artifacts" / "classification_v3"
DEPLOYED = V3 / "horizons"
SENTINEL_RUN = V3 / "horizons_sentinel"
BASE_RUN = V3 / "horizons_base"
MODELS_DEPLOYED = ROOT / "models" / "pm25_alert_v3_horizons"
MODELS_SENTINEL = ROOT / "models" / "pm25_alert_v3_horizons_sentinel"
MODELS_BASE = ROOT / "models" / "pm25_alert_v3_horizons_base"
REGIONAL = ROOT / "artifacts" / "regional"
DOWNSTREAM = REGIONAL / "ablation_downstream.csv"
# Schema of ablation_downstream.csv as first written by scripts/run_sentinel_downstream.py.
DOWNSTREAM_COLS = ("task", "horizon_or_metric", "base", "sentinel", "delta", "ci_lo", "ci_hi", "ci_method", "split", "decision")
TASK = "H3 next-day 4 levels"

CAVEAT = (
    "Sentinel weather is ERA5 reanalysis (Open-Meteo archive); ERA5 assimilates a 12-hour window, so the value "
    "at t is partly informed by later observations. Gains are an upper bound for real time."
)
METRICS = ("macro_f1", "kappa_qw", "f1_red", "acc_change")
FILES_WITH_DEPLOYED = ("horizon_curve.csv", "horizon_curve_summary.json", "decision_note.md")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT)).replace("\\", "/")


def _lock(folder: Path) -> dict[str, Any]:
    return json.loads((folder / "model_lock.json").read_text(encoding="utf-8"))


def runs() -> dict[str, Path]:
    """Folder of each feature set's run, wherever it currently lives."""
    out: dict[str, Path] = {}
    for folder in (DEPLOYED, SENTINEL_RUN, BASE_RUN):
        if (folder / "model_lock.json").is_file():
            fs = _lock(folder).get("feature_set", mh.FEATURE_SET_BASE)
            out.setdefault(fs, folder)
    missing = [fs for fs in mh.FEATURE_SETS if fs not in out]
    if missing:
        raise SystemExit(f"no finished run for feature set(s) {missing}")
    return out


def out_dir() -> Path:
    d = DEPLOYED / "sentinel_ablation"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _shown(folder: Path) -> str:
    return _lock(folder)["strip"]["display_variant"]


def _chosen_rows(folder: Path, split: str) -> pd.DataFrame:
    m = pd.read_csv(folder / "metrics.csv")
    m = m[(m["mode"] == mh.MODE_CAUSAL) & (m["kind"] == "model") & (m["chosen"].astype(str) == "True") & (m["split"] == split)]
    return m.set_index("horizon_h").sort_index()


def _strip_rows(folder: Path, split: str) -> pd.DataFrame:
    s = pd.read_csv(folder / "strip_smoothing.csv")
    s = s[(s["split"] == split) & (s["variant"] == _shown(folder))]
    return s.set_index("horizon_h").sort_index()


# ---------------------------------------------------------------------------
def stage_decide() -> dict[str, Any]:
    r = runs()
    rows = []
    val_f1: dict[str, dict[int, float]] = {}
    for fs, folder in r.items():
        raw = _chosen_rows(folder, "val")
        strip = _strip_rows(folder, "val")
        val_f1[fs] = {int(h): float(v) for h, v in raw["macro_f1"].items()}
        for h in raw.index:
            rows.append(
                {
                    "horizon_h": int(h),
                    "feature_set": fs,
                    "model": raw.loc[h, "model"],
                    "decision_alpha": raw.loc[h, "decision_alpha"],
                    **{f"raw_{k}": float(raw.loc[h, k]) for k in METRICS},
                    "strip_variant": _shown(folder),
                    **{f"strip_{k}": float(strip.loc[h, k]) for k in METRICS},
                }
            )
    val = pd.DataFrame(rows).sort_values(["horizon_h", "feature_set"])
    wide = val.pivot(index="horizon_h", columns="feature_set")
    comp = pd.DataFrame({"horizon_h": wide.index})
    for col in ("model", *[f"raw_{k}" for k in METRICS], "strip_variant", *[f"strip_{k}" for k in METRICS]):
        for fs in mh.FEATURE_SETS:
            comp[f"{col}_{fs}"] = wide[(col, fs)].to_numpy()
        if col not in ("model", "strip_variant"):
            comp[f"{col}_delta"] = comp[f"{col}_{mh.FEATURE_SET_SENTINEL}"] - comp[f"{col}_{mh.FEATURE_SET_BASE}"]
    chosen = mh.choose_feature_set(val_f1)
    means = {fs: float(np.mean(list(v.values()))) for fs, v in val_f1.items()}
    d = out_dir()
    comp.to_csv(d / "val_by_horizon.csv", index=False)
    decision = {
        "created_at_utc": _utc_now(),
        "rule": mh.FEATURE_SET_RULE,
        "rule_fixed_in": "src/classification/multi_horizon.py (FEATURE_SET_RULE, choose_feature_set)",
        "val_macro_f1_by_horizon": {fs: {str(h): f for h, f in v.items()} for fs, v in val_f1.items()},
        "val_macro_f1_mean": means,
        "val_macro_f1_mean_rounded": {fs: round(v, 6) for fs, v in means.items()},
        "product_feature_set": chosen,
        "horizons_better_with_sentinel_val": int((comp["raw_macro_f1_delta"] > 0).sum()),
        "runs": {fs: _rel(p) for fs, p in r.items()},
        "test_read": False,
        "caveat": CAVEAT,
    }
    (d / "decision.json").write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding="utf-8")
    print(comp[["horizon_h", "model_base", "model_sentinel", "raw_macro_f1_base", "raw_macro_f1_sentinel", "raw_macro_f1_delta",
                "raw_kappa_qw_delta", "raw_f1_red_delta", "raw_acc_change_delta"]].to_string(index=False))
    print(json.dumps({k: decision[k] for k in ("val_macro_f1_mean", "product_feature_set")}, indent=1))
    return decision


# ---------------------------------------------------------------------------
def _pred(folder: Path, h: int) -> pd.DataFrame:
    p = pd.read_parquet(folder / "predictions" / f"h{h:02d}.parquet")
    return p[p["split"] == "test"].sort_values(["station_key", "event_time_local"]).reset_index(drop=True)


def stage_test() -> None:
    d = out_dir()
    dec = json.loads((d / "decision.json").read_text(encoding="utf-8"))
    r = runs()
    fb, fs_ = r[mh.FEATURE_SET_BASE], r[mh.FEATURE_SET_SENTINEL]
    shown = {mh.FEATURE_SET_BASE: _shown(fb), mh.FEATURE_SET_SENTINEL: _shown(fs_)}
    horizons = sorted(int(h) for h in dec["val_macro_f1_by_horizon"][mh.FEATURE_SET_BASE])
    boot_rows, test_rows = [], []
    for h in horizons:
        b, s = _pred(fb, h), _pred(fs_, h)
        keys = ["station_key", "event_time_local", "y_level"]
        if not b[keys].equals(s[keys]):
            raise RuntimeError(f"h={h}: the two runs do not hold the same test rows")
        y = b["y_level"].to_numpy(dtype=int)
        cur = mh.pm25_level(b["pm25_ug_m3"].to_numpy(dtype=float))
        blocks = mh.block_ids(b["event_time_local"])
        variants = {
            "raw": (b["pred_level"].to_numpy(), s["pred_level"].to_numpy()),
            "shown_strip": (
                b["pred_level_smooth" if shown[mh.FEATURE_SET_BASE] == "smoothed" else "pred_level"].to_numpy(),
                s["pred_level_smooth" if shown[mh.FEATURE_SET_SENTINEL] == "smoothed" else "pred_level"].to_numpy(),
            ),
        }
        for variant, (pb, ps) in variants.items():
            lvl = mh.bootstrap_level_deltas(blocks, y, ps, pb)
            lvl["acc_change"] = mh.bootstrap_change_acc_delta(blocks, y, cur, ps, pb)
            mb, ms = mh.level_metrics(y, pb), mh.level_metrics(y, ps)
            cb, cs = mh.change_hour_scores(y, pb, cur), mh.change_hour_scores(y, ps, cur)
            for metric, v in lvl.items():
                vb = cb["acc_change"] if metric == "acc_change" else mb[metric]
                vs = cs["acc_change"] if metric == "acc_change" else ms[metric]
                boot_rows.append(
                    {
                        "horizon_h": h,
                        "variant": variant,
                        "metric": metric,
                        "base": vb,
                        "sentinel": vs,
                        "delta": v["delta"],
                        "ci_lo": v["ci_lo"],
                        "ci_hi": v["ci_hi"],
                        "n_blocks": v["n_blocks"],
                        "n_rows": int(len(y)),
                    }
                )
        # (model − persistence) as already scored by each run (same bootstrap, same rows).
        for fs, folder in r.items():
            bt = pd.read_csv(folder / "bootstrap_test.csv")
            bt = bt[(bt["horizon_h"] == h) & (bt["versus"] == "persistence") & bt["mode"].isin([mh.MODE_CAUSAL, "causal_smoothed"])]
            for _, row in bt.iterrows():
                test_rows.append(
                    {
                        "horizon_h": h,
                        "feature_set": fs,
                        "mode": row["mode"],
                        "model": row["model"],
                        "metric": row["metric"],
                        "delta_vs_persistence": row["delta"],
                        "ci_lo": row["ci_lo"],
                        "ci_hi": row["ci_hi"],
                    }
                )
    boot = pd.DataFrame(boot_rows)
    boot.to_csv(d / "bootstrap_test_sentinel_minus_base.csv", index=False)
    vs_p = pd.DataFrame(test_rows)
    vs_p.to_csv(d / "bootstrap_test_vs_persistence.csv", index=False)
    meta = {
        "created_at_utc": _utc_now(),
        "product_feature_set": dec["product_feature_set"],
        "bootstrap": {"block_days": mh.BOOTSTRAP_BLOCK_DAYS, "reps": mh.BOOTSTRAP_REPS, "seed": mh.BOOTSTRAP_SEED},
        "variants": {"raw": "chosen raw per-horizon model", "shown_strip": f"strip each run shows ({shown})"},
        "caveat": CAVEAT,
    }
    (d / "test_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(boot[boot["variant"] == "raw"].to_string(index=False))

    # ---- ablation_downstream.csv: append the H3 rows, keep the other tasks' rows ----
    h3 = []
    val = pd.read_csv(d / "val_by_horizon.csv").set_index("horizon_h")
    for h in horizons:
        for metric in METRICS:
            h3.append(
                {
                    "task": TASK,
                    "horizon_or_metric": f"h={h} · {metric} (raw model)",
                    "base": val.loc[h, f"raw_{metric}_base"],
                    "sentinel": val.loc[h, f"raw_{metric}_sentinel"],
                    "delta": val.loc[h, f"raw_{metric}_delta"],
                    "ci_lo": None,
                    "ci_hi": None,
                    "ci_method": "none (val point; choice rule)",
                    "split": "val",
                    "decision": dec["product_feature_set"],
                }
            )
    for _, row in boot[boot["variant"] == "raw"].iterrows():
        h3.append(
            {
                "task": TASK,
                "horizon_or_metric": f"h={int(row['horizon_h'])} · {row['metric']} (raw model)",
                "base": row["base"],
                "sentinel": row["sentinel"],
                "delta": row["delta"],
                "ci_lo": row["ci_lo"],
                "ci_hi": row["ci_hi"],
                "ci_method": "paired 5-day-block bootstrap, 1000",
                "split": "test",
                "decision": dec["product_feature_set"],
            }
        )
    h3df = pd.DataFrame(h3, columns=list(DOWNSTREAM_COLS))
    h3df.to_csv(d / "ablation_downstream_h3.csv", index=False)
    append_downstream(h3df)


def append_downstream(h3df: pd.DataFrame) -> None:
    """Append to artifacts/regional/ablation_downstream.csv; earlier H3 rows are replaced,
    every other row is kept as it is."""
    REGIONAL.mkdir(parents=True, exist_ok=True)
    if DOWNSTREAM.is_file():
        cur = pd.read_csv(DOWNSTREAM)
        cur = cur[cur["task"] != TASK]
        cols = list(cur.columns) + [c for c in DOWNSTREAM_COLS if c not in cur.columns]
        out = pd.concat([cur, h3df], ignore_index=True).reindex(columns=cols)
    else:
        out = h3df
    tmp = DOWNSTREAM.with_suffix(".csv.tmp")
    out.to_csv(tmp, index=False, quoting=csv.QUOTE_MINIMAL)
    tmp.replace(DOWNSTREAM)
    print(f"{_rel(DOWNSTREAM)}: {len(h3df)} H3 rows, {len(out)} rows in total")


# ---------------------------------------------------------------------------
def stage_promote() -> None:
    dec = json.loads((DEPLOYED / "sentinel_ablation" / "decision.json").read_text(encoding="utf-8"))
    deployed_fs = _lock(DEPLOYED).get("feature_set", mh.FEATURE_SET_BASE)
    if dec["product_feature_set"] == deployed_fs:
        print(f"deployed folder already holds the {deployed_fs} run; nothing to move")
        return
    if dec["product_feature_set"] != mh.FEATURE_SET_SENTINEL or not SENTINEL_RUN.is_dir():
        raise SystemExit("promote expects the +sentinel run in horizons_sentinel/")
    if BASE_RUN.exists() or MODELS_BASE.exists():
        raise SystemExit("horizons_base/ or models/pm25_alert_v3_horizons_base/ already exists")
    DEPLOYED.rename(BASE_RUN)
    SENTINEL_RUN.rename(DEPLOYED)
    MODELS_DEPLOYED.rename(MODELS_BASE)
    MODELS_SENTINEL.rename(MODELS_DEPLOYED)
    # Files that describe the product stay with the deployed folder.
    for name in FILES_WITH_DEPLOYED:
        if (BASE_RUN / name).is_file():
            shutil.move(str(BASE_RUN / name), str(DEPLOYED / name))
    if (BASE_RUN / "figures" / "horizon_curve.png").is_file():
        shutil.move(str(BASE_RUN / "figures" / "horizon_curve.png"), str(DEPLOYED / "figures" / "horizon_curve.png"))
    shutil.move(str(BASE_RUN / "sentinel_ablation"), str(DEPLOYED / "sentinel_ablation"))
    # The model metadata and lock name their own files; rewrite the moved paths.
    for folder, models_dir in ((DEPLOYED, MODELS_DEPLOYED), (BASE_RUN, MODELS_BASE)):
        lock = _lock(folder)
        old_out = lock["outputs"]["metrics"].rsplit("/", 1)[0]
        new_out = _rel(folder)
        text = json.dumps(lock, ensure_ascii=False, indent=2)
        text = text.replace(f'"{old_out}/', f'"{new_out}/')
        for h, path in lock["model_files"].items():
            text = text.replace(path, _rel(models_dir / f"h{h}" / "model.joblib"))
        (folder / "model_lock.json").write_text(text, encoding="utf-8")
    print(f"deployed: {_rel(DEPLOYED)} = +sentinel; base moved to {_rel(BASE_RUN)}; models likewise")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", choices=("decide", "test", "promote"), required=True)
    args = ap.parse_args(argv)
    t0 = time.time()
    {"decide": stage_decide, "test": stage_test, "promote": stage_promote}[args.stage]()
    print(f"stage {args.stage} done in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

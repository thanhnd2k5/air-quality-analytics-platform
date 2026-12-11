#!/usr/bin/env python3
"""H2 (plan v3 §4): state-switch ("flip") model for the t+1 PM2.5 alert.

Order of work, fixed:
  1. Reproduce the published HistGB in-process (test F1 0.926969, onset 304/1,000).
     Stop if it does not match. Nothing under artifacts/classification is written.
  2. Build flip features on the published matrix, purge labels that leave the
     split (rows_inside_split, label_hours = 1). Re-derive the near-threshold zone
     on train and stop unless it equals FLIP_ZONE (written before any scoring).
  3. Fit four HistGB variants on train (P1 / P1-zone / P2 w∈{5,10,20} / P2-zone w∈{5,10,20}).
     τ_up/τ_down, w and the variant are chosen on validation only (VARIANT_RULE in
     src/classification/flip.py). Logistic regression and a tree are fitted for the
     chosen variant as validation-only references. Save the bundle.
  4. Grouped permutation importance (old model on all hours; new model on the rows it
     learns from) and drop-group refits on validation.
  5. Unless --val-only: score test once (chosen variant + baselines), day-block bootstrap,
     predictions, figures.

Outputs: artifacts/classification_v3/flip/, models/pm25_alert_v3_flip/.

Example:
    python scripts/run_classification_flip.py --val-only   # stops before test
    python scripts/run_classification_flip.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

os.environ.setdefault("OMP_NUM_THREADS", "3")

import joblib  # noqa: E402
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import average_precision_score, f1_score  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification.block_bootstrap import (  # noqa: E402
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    paired_day_bootstrap,
)
from src.classification.constants import (  # noqa: E402
    ALERT_TARGET_COL,
    ALERT_THRESHOLD,
    FEATURE_COLS,
)
from src.classification.flip import (  # noqa: E402
    F1_NON_INFERIORITY,
    FAMILY_LABELS,
    FEATURE_SETS,
    FLIP_EXTRA_FEATURES,
    FLIP_ZONE,
    HISTGB_PARAMS,
    LEVEL_RULE,
    LEVEL_RULE_GRID,
    LOGREG_PARAMS,
    MAIN_FAMILY,
    MODEL_VERSION,
    REFERENCE_FAMILIES,
    SWITCH_WEIGHT_GRID,
    TAU_GRID,
    TAU_RULE,
    TREE_DEPTH_RULE,
    VARIANT_LABELS,
    VARIANT_RULE,
    VARIANTS,
    VERDICT_RULE,
    ZONE_RULE,
    ComplementModel,
    add_flip_features,
    add_sentinel_features,
    build_bundle,
    choose_level_cut,
    choose_taus,
    choose_variant,
    choose_zone,
    combine,
    fit_side,
    flip_feature_cols,
    flip_feature_frame,
    in_zone,
    positive_proba,
    purge_to_split,
    save_flip_bundle,
    state_now,
    switch_breakdown,
    switch_label,
    switch_proba,
    switch_weights,
    verdict,
    zone_table,
)
from src.classification.importance import (  # noqa: E402
    FEATURE_GROUPS,
    GROUP_ORDER,
    GROUP_ORDER_WITH_SENTINEL,
    GROUP_SENTINEL,
    GROUP_SLUG,
    group_columns,
    grouped_permutation_importance,
    importance_shares,
)
from src.classification.metrics import classification_metrics, mcnemar, onset_recall  # noqa: E402
from src.classification.models import feature_frame, run_histgb  # noqa: E402
from src.classification.target import add_alert_target  # noqa: E402

OUT = ROOT / "artifacts" / "classification_v3" / "flip"
FIG = OUT / "figures"
MODEL_DIR = ROOT / "models" / "pm25_alert_v3_flip"
MATRIX = ROOT / "artifacts" / "forecasting" / "feature_matrix_v2.parquet"
STATIONS = ROOT / "data" / "raw" / "reference" / "stations.csv"
WIND = ROOT / "artifacts" / "forecasting" / "upwind_poc" / "wind_panel.parquet"
OLD_MODEL = ROOT / "models" / "pm25_alert" / "model.joblib"
OLD_PREDICTIONS = ROOT / "artifacts" / "classification" / "predictions.parquet"
OLD_METRICS = ROOT / "artifacts" / "classification" / "metrics.csv"

PUBLISHED_TEST_F1 = 0.926969
PUBLISHED_ONSET = (304, 1000)
PERMUTATION_REPEATS = 5
FEATURE_PERMUTATION_REPEATS = 3
PERMUTATION_SEED = 42

# Chart inks and categorical slots (dataviz reference palette, light mode).
INK = "#191919"
INK_2 = "#666666"
GRID = "#e6e6e6"
SERIES = ("#257de0", "#f47230", "#00b894")

MODEL_NAMES_VI = {
    "persistence": "Persistence (giữ trạng thái)",
    "level_rule": "Luật mức PM2.5(t) ≥ c",
    "old_locked_histgb": "HistGB cũ (đã khóa)",
    "old_histgb_purged_refit": "HistGB cũ, fit lại sau purge",
    "flip_histgb": "v3_flip (HistGB, bản đã chọn)",
    "flip_logreg": FAMILY_LABELS["logreg"] + " (bản đã chọn, chỉ val)",
    "flip_tree": FAMILY_LABELS["tree"] + " (bản đã chọn, chỉ val)",
}
ZONE_REFERENCE_BANDS = (("up", 60, 115), ("up", 75, 115), ("down", 115, 175), ("down", 115, 200))


def candidate_name(variant: str, w: float | None) -> str:
    return f"variant_{variant}" + ("" if w is None else f"_w{int(w)}")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def _jsonable(value):
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return None if not np.isfinite(f) else f
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, pd.Timestamp):
        return str(value)
    return value


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(_jsonable(payload), indent=2, ensure_ascii=False), encoding="utf-8")


def _log(msg: str, t0: float) -> None:
    line = f"[{time.time() - t0:7.1f}s] {msg}"
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(line.encode(encoding, errors="replace").decode(encoding), flush=True)


# --------------------------------------------------------------------------
# 1. Old model reproduction
# --------------------------------------------------------------------------
def reproduce_old(labeled: pd.DataFrame, out_dir: Path, t0: float) -> dict[str, Any]:
    _log("reproduce published HistGB (run_histgb on the published rows)", t0)
    refit = run_histgb(labeled)
    test = (labeled["split"] == "test").to_numpy()
    f1 = refit.metrics["test"]["f1"]
    onset = onset_recall(
        labeled.loc[test, "pm25_ug_m3"], labeled.loc[test, ALERT_TARGET_COL], refit.pred[test], ALERT_THRESHOLD
    )

    locked = joblib.load(OLD_MODEL)
    x_old = feature_frame(labeled, locked["feature_cols"])
    proba_locked = locked["estimator"].predict_proba(x_old)[:, 1]
    pred_locked = (proba_locked >= float(locked["probability_cutoff"])).astype(int)
    stored = pd.read_parquet(OLD_PREDICTIONS, columns=["station_key", "event_time_local", "proba_locked", "pred_locked"])
    stored["event_time_local"] = pd.to_datetime(stored["event_time_local"])
    keys = labeled[["station_key", "event_time_local"]].copy()
    keys["station_key"] = keys["station_key"].astype(int)
    stored["station_key"] = stored["station_key"].astype(int)
    merged = keys.merge(stored, on=["station_key", "event_time_local"], how="left", validate="one_to_one")
    locked_test_f1 = float(f1_score(labeled.loc[test, ALERT_TARGET_COL], pred_locked[test]))
    locked_onset = onset_recall(
        labeled.loc[test, "pm25_ug_m3"], labeled.loc[test, ALERT_TARGET_COL], pred_locked[test], ALERT_THRESHOLD
    )
    published = pd.read_csv(OLD_METRICS)
    pub = published[(published["model"] == "hist_gradient_boosting") & (published["split"] == "test")].iloc[0]

    report = {
        "procedure": "add_alert_target(matrix, horizon=1); run_histgb(df) — src/classification/models.py",
        "rows": int(len(labeled)),
        "refit": {
            "threshold": refit.threshold,
            "test_f1": float(f1),
            "test_f1_rounded": round(float(f1), 6),
            "test_onset_detected": onset["detected"],
            "test_onsets": onset["onsets"],
            "val_f1": float(refit.metrics["val"]["f1"]),
        },
        "locked_model_joblib": {
            "path": _rel(OLD_MODEL),
            "probability_cutoff": float(locked["probability_cutoff"]),
            "test_f1": locked_test_f1,
            "test_onset_detected": locked_onset["detected"],
            "max_abs_proba_diff_vs_predictions_parquet": float(
                np.nanmax(np.abs(merged["proba_locked"].to_numpy(dtype=float) - proba_locked))
            ),
            "pred_mismatches_vs_predictions_parquet": int(
                (merged["pred_locked"].to_numpy(dtype=int) != pred_locked).sum()
            ),
        },
        "published_metrics_csv": {"test_f1": float(pub["f1"]), "threshold": float(pub["threshold"])},
        "expected": {"test_f1": PUBLISHED_TEST_F1, "onset": list(PUBLISHED_ONSET)},
    }
    ok = (
        round(float(f1), 6) == PUBLISHED_TEST_F1
        and (onset["detected"], onset["onsets"]) == PUBLISHED_ONSET
        and round(locked_test_f1, 6) == PUBLISHED_TEST_F1
        and report["locked_model_joblib"]["pred_mismatches_vs_predictions_parquet"] == 0
    )
    report["reproduced"] = bool(ok)
    report["checked_at"] = _utc_now()
    _write_json(out_dir / "old_model_reproduction.json", report)
    if not ok:
        raise SystemExit("Old model did not reproduce — stopping before any new model. See old_model_reproduction.json")
    _log(f"old model reproduced: test F1 {f1:.6f}, onset {onset['detected']}/{onset['onsets']}", t0)
    return {"report": report, "proba_locked": proba_locked, "pred_locked": pred_locked, "locked": locked}


# --------------------------------------------------------------------------
# Scoring helpers
# --------------------------------------------------------------------------
def score_rows(name: str, split: str, state, y, pred, proba=None, extra: dict | None = None) -> dict[str, Any]:
    m = classification_metrics(y, pred, proba)
    sb = switch_breakdown(state, y, pred)
    pm_state = np.asarray(state, dtype=int)
    row = {
        "model": name,
        "model_vi": MODEL_NAMES_VI.get(name, name),
        "split": split,
        **{k: m[k] for k in ("n", "positives", "tp", "fp", "fn", "tn", "accuracy", "precision", "recall", "f1", "roc_auc", "pr_auc")},
        "false_alarms": m["fp"],
        "onsets": sb["switch_up_n"],
        "onsets_detected": sb["switch_up_correct"],
        "onsets_detected_per_1000": 1000.0 * sb["switch_up_correct"] / sb["switch_up_n"] if sb["switch_up_n"] else np.nan,
        "switch_n": sb["switch_all_n"],
        "switch_accuracy": sb["switch_all_accuracy"],
        "switch_up_accuracy": sb["switch_up_accuracy"],
        "switch_down_accuracy": sb["switch_down_accuracy"],
        "stay_accuracy": sb["stay_accuracy"],
        "switch_f1": sb["switch_f1"],
        "switch_calls": sb["switch_calls"],
        "false_up_flips": sb["false_up_flips"],
        "false_down_flips": sb["false_down_flips"],
        "rows_state_1": int(pm_state.sum()),
        **(switch_ap(state, y, proba) if proba is not None else {"switch_ap_up": np.nan, "switch_ap_down": np.nan}),
    }
    if extra:
        row.update(extra)
    return row


def switch_ap(state, y, p_alert) -> dict[str, float]:
    """Threshold-free switch skill per side from a P(alert at t+1).

    Up side (s_t = 0): P(alert) is P(switch up). Down side (s_t = 1): 1 − P(alert)
    is P(switch down). Persistence has no score and gets none.
    """
    s = np.asarray(state, dtype=int)
    yy = np.asarray(y, dtype=int)
    pa = np.asarray(p_alert, dtype=float)
    out = {}
    for side, value in (("up", 0), ("down", 1)):
        rows = s == value
        target = (yy[rows] != value).astype(int)
        score = pa[rows] if value == 0 else 1.0 - pa[rows]
        out[f"switch_ap_{side}"] = (
            float(average_precision_score(target, score)) if 0 < target.sum() < len(target) else float("nan")
        )
    return out


def flip_accuracy_rows(name: str, split: str, state, y, pred) -> list[dict[str, Any]]:
    sb = switch_breakdown(state, y, pred)
    labels = {
        "switch_up": "Lên (sạch → vượt 115)",
        "switch_down": "Xuống (vượt → dưới 115)",
        "switch_all": "Mọi giờ đổi trạng thái",
        "stay": "Giờ giữ trạng thái",
    }
    return [
        {
            "model": name,
            "model_vi": MODEL_NAMES_VI.get(name, name),
            "split": split,
            "hours": key,
            "hours_vi": label,
            "n": sb[f"{key}_n"],
            "correct": sb[f"{key}_correct"],
            "accuracy": sb[f"{key}_accuracy"],
        }
        for key, label in labels.items()
    ]


def alert_proba_from_flip(state: np.ndarray, p_switch: np.ndarray) -> np.ndarray:
    """P(alert at t+1) implied by the flip model (for PR-AUC only)."""
    return np.where(state == 1, 1.0 - p_switch, p_switch)


# --------------------------------------------------------------------------
# 3. Fit variants on train, choose on validation
# --------------------------------------------------------------------------
def fit_variant(
    family: str,
    variant: str,
    w: float | None,
    x: pd.DataFrame,
    state: np.ndarray,
    y: np.ndarray,
    train: np.ndarray,
    val: np.ndarray,
    zone_mask: np.ndarray,
    *,
    feature_cols: list[str] | None = None,
    tree_depths: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Fit one variant on train rows only. Returns P(switch) on every row (0 outside the zone).

    P1: up on s_t = 0 rows, down on s_t = 1 rows, target = switch.
    P2: one model on every hour, target = y_alert, switch hours weighted by w in fit only.
    "_zone": training rows and scored rows restricted to PM2.5(t) ∈ FLIP_ZONE.
    """
    cols = feature_cols or list(x.columns)
    xs = x.loc[:, cols]
    switch = switch_label(state, y)
    active = zone_mask if variant.endswith("_zone") else np.ones(len(x), dtype=bool)
    info: dict[str, Any] = {}
    if variant.startswith("p1"):
        models = {}
        for side, s_value in (("up", 0), ("down", 1)):
            tr = train & (state == s_value) & active
            va = val & (state == s_value) & active
            depth = None if tree_depths is None else tree_depths.get(side)
            est, side_info = fit_side(family, xs.loc[tr], switch[tr], x_val=xs.loc[va], y_val=switch[va], tree_depth=depth)
            models[side] = est
            info[side] = side_info
        up, down = models["up"], models["down"]
    else:
        tr = train & active
        va = val & active
        weight = switch_weights(y[tr], state[tr], float(w))
        depth = None if tree_depths is None else tree_depths.get("single")
        est, single_info = fit_side(
            family, xs.loc[tr], y[tr], x_val=xs.loc[va], y_val=y[va], tree_depth=depth, sample_weight=weight
        )
        single_info["train_switch_hours"] = int(switch[tr].sum())
        single_info["switch_weight"] = float(w)
        info["single"] = single_info
        up, down = est, ComplementModel(est)
    p = switch_proba(up, down, xs, state, active)
    return {"family": family, "variant": variant, "w": w, "up": up, "down": down, "info": info,
            "p_switch": p, "feature_cols": cols, "active": active}


def tree_depths_of(fit: dict[str, Any]) -> dict[str, int] | None:
    if fit["family"] != "tree":
        return None
    return {k: v["tree_depth"] for k, v in fit["info"].items()}


def tune_on_val(fit: dict[str, Any], state: np.ndarray, y: np.ndarray, val: np.ndarray) -> dict[str, Any]:
    """τ by TAU_RULE on validation; adds pred on every row and validation scores."""
    taus = choose_taus(state[val], y[val], fit["p_switch"][val])
    fit["tau_up"] = taus["tau_up"]
    fit["tau_down"] = taus["tau_down"]
    fit["val_f1"] = taus["f1"]
    fit["tau_grid"] = taus["grid"]
    fit["pred"] = combine(state, fit["p_switch"], taus["tau_up"], taus["tau_down"])
    fit["val_sb"] = switch_breakdown(state[val], y[val], fit["pred"][val])
    return fit


def candidate_row(fit: dict[str, Any], y: np.ndarray, val: np.ndarray, old_val_f1: float) -> dict[str, Any]:
    sb = fit["val_sb"]
    pred = fit["pred"][val]
    return {
        "variant": fit["variant"],
        "variant_vi": VARIANT_LABELS[fit["variant"]],
        "family": fit["family"],
        "w": fit["w"],
        "tau_up": fit["tau_up"],
        "tau_down": fit["tau_down"],
        "val_f1": fit["val_f1"],
        "val_delta_f1_vs_old_locked": fit["val_f1"] - old_val_f1,
        "eligible_f1": bool(fit["val_f1"] >= old_val_f1 - F1_NON_INFERIORITY),
        "val_switch_accuracy": sb["switch_all_accuracy"],
        "val_switch_up_accuracy": sb["switch_up_accuracy"],
        "val_switch_down_accuracy": sb["switch_down_accuracy"],
        "val_false_alarms": int(np.sum((pred == 1) & (y[val] == 0))),
        "val_switch_calls": sb["switch_calls"],
        "train_rows": {k: v.get("n_train") for k, v in fit["info"].items()},
    }


# --------------------------------------------------------------------------
# 4. Importance (validation only)
# --------------------------------------------------------------------------
def run_importance(
    frame: pd.DataFrame,
    x_new: pd.DataFrame,
    state: np.ndarray,
    y: np.ndarray,
    val: np.ndarray,
    chosen: dict[str, Any],
    tau_up: float,
    tau_down: float,
    locked: dict[str, Any],
    t0: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(a) old model on all validation hours; (b) the new model on the rows it learns
    from (validation hours inside the zone when the chosen variant has one). The old
    model is also measured on (b)'s rows so the two switch-hour columns compare like with like."""
    old_est = locked["estimator"]
    old_cut = float(locked["probability_cutoff"])
    y_all = y[val]
    x_old_all = feature_frame(frame.loc[val], locked["feature_cols"]).reset_index(drop=True)
    own = chosen["active"][val]
    zone_txt = "in zone" if not own.all() else "all hours"
    s_val = state[val][own]
    y_val = y_all[own]
    sw_val = switch_label(s_val, y_val)
    x_old = x_old_all.loc[own].reset_index(drop=True)
    x_flip = x_new.loc[val, chosen["feature_cols"]].reset_index(drop=True).loc[own].reset_index(drop=True)
    up_rows = s_val == 0
    dn_rows = s_val == 1
    x_up = x_flip.loc[up_rows].reset_index(drop=True)
    x_dn = x_flip.loc[dn_rows].reset_index(drop=True)
    sw_up = sw_val[up_rows]
    sw_dn = sw_val[dn_rows]
    up_model = chosen["up"]
    dn_model = chosen["down"]

    def old_f1(xp):
        return f1_score(y_all, (old_est.predict_proba(xp)[:, 1] >= old_cut).astype(int))

    def old_ap(xp):
        return average_precision_score(y_all, old_est.predict_proba(xp)[:, 1])

    def old_switch_f1(xp):
        pred = (old_est.predict_proba(xp)[:, 1] >= old_cut).astype(int)
        return switch_breakdown(s_val, y_val, pred)["switch_f1"]

    def up_f1(xp):
        return f1_score(sw_up, (positive_proba(up_model, xp) >= tau_up).astype(int))

    def up_ap(xp):
        return average_precision_score(sw_up, positive_proba(up_model, xp))

    def dn_f1(xp):
        return f1_score(sw_dn, (positive_proba(dn_model, xp) >= tau_down).astype(int))

    def dn_ap(xp):
        return average_precision_score(sw_dn, positive_proba(dn_model, xp))

    def flip_switch_f1(xp):
        p = switch_proba(up_model, dn_model, xp, s_val)
        return switch_breakdown(s_val, y_val, combine(s_val, p, tau_up, tau_down))["switch_f1"]

    def flip_ap(xp):
        return average_precision_score(sw_val, switch_proba(up_model, dn_model, xp, s_val))

    old_groups = group_columns(list(locked["feature_cols"]))
    new_groups = group_columns(chosen["feature_cols"])
    specs = [
        # key, model label, rows, metric, score_fn, x, groups, strata, shuffle note
        ("old_all_hours", "Mô hình cũ — mọi giờ", "val, all hours", "alert F1 at cut-off 0.50", old_f1, x_old_all, old_groups, None, "all rows"),
        ("old_all_hours", "Mô hình cũ — mọi giờ", "val, all hours", "alert average precision", old_ap, x_old_all, old_groups, None, "all rows"),
        ("old_switch_hours", "Mô hình cũ — giờ đổi trạng thái", f"val, {zone_txt}", "switch F1 (ŷ≠s_t vs y≠s_t)", old_switch_f1, x_old, old_groups, s_val, "within s_t"),
        ("flip_switch_hours", "Mô hình mới — giờ đổi trạng thái", f"val, {zone_txt}", "switch F1 (ŷ≠s_t vs y≠s_t)", flip_switch_f1, x_flip, new_groups, s_val, "within s_t"),
        ("flip_switch_hours", "Mô hình mới — giờ đổi trạng thái", f"val, {zone_txt}", "switch average precision", flip_ap, x_flip, new_groups, s_val, "within s_t"),
        ("flip_up", "Phía up — dòng s_t = 0", f"val, s_t = 0, {zone_txt}", f"switch F1 at τ_up {tau_up:.2f}", up_f1, x_up, new_groups, None, "own rows"),
        ("flip_up", "Phía up — dòng s_t = 0", f"val, s_t = 0, {zone_txt}", "switch average precision", up_ap, x_up, new_groups, None, "own rows"),
        ("flip_down", "Phía down — dòng s_t = 1", f"val, s_t = 1, {zone_txt}", f"switch F1 at τ_down {tau_down:.2f}", dn_f1, x_dn, new_groups, None, "own rows"),
        ("flip_down", "Phía down — dòng s_t = 1", f"val, s_t = 1, {zone_txt}", "switch average precision", dn_ap, x_dn, new_groups, None, "own rows"),
    ]
    frames = []
    for key, label, rows, metric, fn, xx, groups, strata, note in specs:
        _log(f"grouped permutation: {key} / {metric}", t0)
        imp = grouped_permutation_importance(
            fn, xx, groups, n_repeats=PERMUTATION_REPEATS, seed=PERMUTATION_SEED, strata=strata
        )
        imp.insert(0, "metric_kind", "f1" if "F1" in metric else "average_precision")
        imp.insert(0, "metric", metric)
        imp.insert(0, "shuffle", note)
        imp.insert(0, "rows", rows)
        imp.insert(0, "n_rows", int(len(xx)))
        imp.insert(0, "model_vi", label)
        imp.insert(0, "model", key)
        imp["group_slug"] = imp["group"].map(GROUP_SLUG)
        imp["share_of_positive_drop"] = importance_shares(imp.set_index("group")["drop_mean"]).to_numpy()
        frames.append(imp)
    groups_table = pd.concat(frames, ignore_index=True)

    # Single-feature permutation (secondary; shows which columns inside a group carry it).
    feat_frames = []
    for key, fn, xx, cols, strata in (
        ("old_all_hours", old_f1, x_old_all, list(locked["feature_cols"]), None),
        ("flip_switch_hours", flip_switch_f1, x_flip, chosen["feature_cols"], s_val),
    ):
        _log(f"single-feature permutation: {key}", t0)
        single = grouped_permutation_importance(
            fn, xx, {c: [c] for c in cols}, n_repeats=FEATURE_PERMUTATION_REPEATS, seed=PERMUTATION_SEED, strata=strata
        ).rename(columns={"group": "feature"})
        single.insert(0, "model", key)
        single["group"] = single["feature"].map(FEATURE_GROUPS)
        feat_frames.append(single)
    features_table = pd.concat(feat_frames, ignore_index=True)
    return groups_table, features_table


def run_drop_group(
    frame: pd.DataFrame,
    x_new: pd.DataFrame,
    state: np.ndarray,
    y: np.ndarray,
    switch: np.ndarray,
    train: np.ndarray,
    val: np.ndarray,
    chosen: dict[str, Any],
    full_val: dict[str, Any],
    old_purged,
    t0: float,
) -> pd.DataFrame:
    rows = []
    family = chosen["family"]
    tree_depths = tree_depths_of(chosen)
    groups = group_columns(chosen["feature_cols"])
    s_val = state[val]
    y_val = y[val]

    def _val_scores(pred, p_alert) -> dict[str, float]:
        sb = switch_breakdown(s_val, y_val, pred)
        return {
            **{f"val_{k}": v for k, v in switch_ap(s_val, y_val, p_alert).items()},
            "val_f1": float(f1_score(y_val, pred)),
            "val_switch_accuracy": sb["switch_all_accuracy"],
            "val_switch_up_accuracy": sb["switch_up_accuracy"],
            "val_switch_down_accuracy": sb["switch_down_accuracy"],
            "val_switch_f1": sb["switch_f1"],
            "val_false_alarms": int(np.sum((pred == 1) & (y_val == 0))),
        }

    base_new = _val_scores(full_val["pred_val"], alert_proba_from_flip(s_val, full_val["p_val"]))
    rows.append({"model": "flip", "family": family, "variant": chosen["variant"], "switch_weight": chosen["w"],
                 "dropped_group": "(none)", "n_features": len(chosen["feature_cols"]),
                 "tau_up": full_val["tau_up"], "tau_down": full_val["tau_down"], **base_new})
    for group, cols in groups.items():
        if not cols:
            continue
        keep = [c for c in chosen["feature_cols"] if c not in cols]
        _log(f"drop-group refit (flip/{family}): without {GROUP_SLUG[group]}", t0)
        fit = fit_variant(family, chosen["variant"], chosen["w"], x_new, state, y, train, val, chosen["active"],
                          feature_cols=keep, tree_depths=tree_depths)
        taus = choose_taus(s_val, y_val, fit["p_switch"][val])
        pred = combine(s_val, fit["p_switch"][val], taus["tau_up"], taus["tau_down"])
        rows.append({"model": "flip", "family": family, "variant": chosen["variant"], "switch_weight": chosen["w"],
                     "dropped_group": group, "n_features": len(keep),
                     "tau_up": taus["tau_up"], "tau_down": taus["tau_down"],
                     **_val_scores(pred, alert_proba_from_flip(s_val, fit["p_switch"][val]))})

    # Old procedure (HistGB on all hours, cut-off on val) without each group, same purged rows.
    dev = frame.loc[train | val].reset_index(drop=True)
    dev_val = (dev["split"] == "val").to_numpy()
    old_groups = group_columns(list(FEATURE_COLS))
    # Baseline = the purged refit of the old procedure (same rows, same cut-off search).
    base_scores = _val_scores(old_purged.pred[val], old_purged.proba[val])
    rows.append({"model": "old_procedure", "family": "histgb_all_hours", "dropped_group": "(none)",
                 "n_features": len(FEATURE_COLS), "cutoff": old_purged.threshold, **base_scores})
    for group, cols in old_groups.items():
        if not cols:
            continue
        keep = [c for c in FEATURE_COLS if c not in cols]
        _log(f"drop-group refit (old procedure): without {GROUP_SLUG[group]}", t0)
        res = run_histgb(dev, feature_cols=keep)
        rows.append({"model": "old_procedure", "family": "histgb_all_hours", "dropped_group": group,
                     "n_features": len(keep), "cutoff": res.threshold,
                     **_val_scores(res.pred[dev_val], res.proba[dev_val])})

    table = pd.DataFrame(rows)
    for col in ("val_f1", "val_switch_accuracy", "val_switch_up_accuracy", "val_switch_down_accuracy", "val_switch_f1",
                "val_switch_ap_up", "val_switch_ap_down"):
        ref = table.groupby("model")[col].transform(lambda s: s.iloc[0])
        table[f"drop_{col}"] = ref - table[col]
    table["group_slug"] = table["dropped_group"].map(GROUP_SLUG).fillna("none")
    return table


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------
def _style(ax) -> None:
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(INK_2)
    ax.tick_params(colors=INK_2, labelcolor=INK)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _share_bars(ax, groups, series, xlabel) -> None:
    """Horizontal grouped bars; ``series`` = [(values in %, label, color), ...]. NaN = group absent."""
    y = np.arange(len(groups))
    h = 0.8 / len(series)
    for i, (values, label, color) in enumerate(series):
        offset = (i - (len(series) - 1) / 2) * h
        vals = np.asarray(values, dtype=float)
        bars = ax.barh(y + offset, np.nan_to_num(vals), height=h - 0.03, color=color, label=label)
        for bar, v in zip(bars, vals):
            txt = "không có nhóm này" if not np.isfinite(v) else f"{v:.0f}%"
            ax.text(bar.get_width() + 1.0, bar.get_y() + bar.get_height() / 2, txt, va="center",
                    ha="left", fontsize=7.5, color=INK if np.isfinite(v) else INK_2)
    ax.set_yticks(y, groups)
    if not ax.yaxis_inverted():
        ax.invert_yaxis()
    ax.set_xlim(0, 105)
    ax.set_xlabel(xlabel, color=INK)
    _style(ax)
    ax.legend(frameon=False, fontsize=8, loc="lower right", labelcolor=INK)


def _plot_groups(table: pd.DataFrame, col: str = "group") -> list[str]:
    """Six groups, plus the sentinel group when a model in the table has it."""
    return list(GROUP_ORDER_WITH_SENTINEL if (table[col] == GROUP_SENTINEL).any() else GROUP_ORDER)


def _shares(table: pd.DataFrame, model: str) -> list[float]:
    sub = table[(table["model"] == model) & (table["metric_kind"] == "f1")].set_index("group")
    return [
        np.nan if g not in sub.index or int(sub.loc[g, "n_features"]) == 0
        else 100 * float(sub.loc[g, "share_of_positive_drop"])
        for g in _plot_groups(table)
    ]


def plot_importance_main(groups_table: pd.DataFrame, path: Path) -> None:
    """Two panels sharing the group axis: (1) the old model on every hour; (2) switch hours, old
    model vs the new one measured the same way, so the shift is not credited to the model alone.
    Groups are ordered by the new model's share on switch hours."""
    groups = _plot_groups(groups_table)
    old_all = dict(zip(groups, _shares(groups_table, "old_all_hours")))
    old_sw = dict(zip(groups, _shares(groups_table, "old_switch_hours")))
    new_sw = dict(zip(groups, _shares(groups_table, "flip_switch_hours")))
    order = sorted(groups, key=lambda g: -np.nan_to_num(new_sw[g], nan=-1))
    y = np.arange(len(order))
    grey = "#9aa5b1"
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.6, 4.4), sharey=True, gridspec_kw={"width_ratios": [1, 1.35]})

    def bars(ax, values, offset, height, color):
        vals = np.array([values[g] for g in order], dtype=float)
        ax.barh(y + offset, np.nan_to_num(vals), height=height, color=color)
        for yy, v in zip(y + offset, vals):
            if np.isfinite(v):
                ax.text(v + 1.2, yy, f"{v:.0f}%", va="center", ha="left", fontsize=8, color=INK)
            else:
                ax.text(1.2, yy, "không có", va="center", ha="left", fontsize=7.5, color=INK_2, style="italic")

    bars(ax1, old_all, 0.0, 0.5, grey)
    ax1.set_title("Mọi giờ · mô hình cũ", color=INK, fontsize=10, loc="left")
    bars(ax2, old_sw, -0.2, 0.36, grey)
    bars(ax2, new_sw, 0.2, 0.36, SERIES[1])
    ax2.set_title("Giờ đổi trạng thái · cũ (xám) và mới (cam)", color=INK, fontsize=10, loc="left")
    ax1.set_yticks(y, order)
    ax1.invert_yaxis()
    for ax in (ax1, ax2):
        _style(ax)
        ax.set_xlim(0, 100)
        ax.set_xticks([0, 25, 50, 75, 100])
        ax.xaxis.grid(True, color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(axis="y", length=0, labelsize=9.5)
        ax.set_xlabel("% độ quan trọng", color=INK_2, fontsize=8.5)
    fig.suptitle("Mô hình dựa vào nhóm đặc trưng nào", x=0.01, y=0.995, ha="left", fontsize=12, color=INK)
    fig.text(
        0.01, 0.015,
        f"Hoán vị theo nhóm trên tập val 2016 H1, {PERMUTATION_REPEATS} lần xáo mỗi nhóm. Mọi giờ: giảm F1 cảnh báo. "
        "Giờ đổi trạng thái: giảm F1 nhận ra giờ đổi, xáo trong cùng trạng thái hiện tại.",
        fontsize=7, color=INK_2,
    )
    fig.tight_layout(rect=(0, 0.05, 1, 0.99))
    fig.savefig(path, dpi=170)
    plt.close(fig)


def plot_importance_detail(groups_table: pd.DataFrame, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(7.2, 4.4))
    _share_bars(
        ax,
        _plot_groups(groups_table),
        [
            (_shares(groups_table, "flip_up"), "up: dòng s_t = 0, đoán giờ lên", SERIES[0]),
            (_shares(groups_table, "flip_down"), "down: dòng s_t = 1, đoán giờ xuống", SERIES[1]),
        ],
        "Phần trăm độ quan trọng",
    )
    ax.set_title("Hai nửa của mô hình đổi trạng thái", color=INK, fontsize=11, loc="left")
    fig.text(0.01, 0.01, "Giảm F1 nhận ra giờ đổi ở ngưỡng τ của mỗi nửa, trên đúng dòng của nửa đó (val 2016 H1).",
             fontsize=7, color=INK_2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, dpi=160)
    plt.close(fig)


def plot_drop_group(table: pd.DataFrame, path: Path) -> None:
    groups = _plot_groups(table, "dropped_group")
    y = np.arange(len(groups))
    h = 0.38
    series = (
        ("old_procedure", "HistGB cũ (mọi giờ), fit lại", SERIES[0]),
        ("flip", "Mô hình đổi trạng thái, fit lại", SERIES[1]),
    )
    panels = (
        ("drop_val_switch_accuracy", "Giảm tỉ lệ đúng ở giờ đổi trạng thái\n(τ / ngưỡng chọn lại trên val)"),
        ("drop_val_switch_ap_up", "Giảm AP nhận ra giờ lên\n(không phụ thuộc ngưỡng)"),
        ("drop_val_switch_ap_down", "Giảm AP nhận ra giờ xuống\n(không phụ thuộc ngưỡng)"),
    )
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.6), sharey=True)
    for ax, (col, title) in zip(axes, panels):
        for i, (model, label, color) in enumerate(series):
            sub = table[(table["model"] == model) & (table["dropped_group"] != "(none)")].set_index("dropped_group")
            vals = np.array([100 * float(sub.loc[g, col]) if g in sub.index else np.nan for g in groups])
            offset = -h / 2 if i == 0 else h / 2
            ax.barh(y + offset, np.nan_to_num(vals), height=h - 0.04, color=color, label=label)
            for yy, v in zip(y + offset, vals):
                txt = "không có" if not np.isfinite(v) else f"{v:+.1f}"
                ax.text(max(v, 0) if np.isfinite(v) else 0, yy, " " + txt, va="center", fontsize=7.5,
                        color=INK if np.isfinite(v) else INK_2)
        ax.axvline(0, color=INK_2, linewidth=0.8)
        ax.set_yticks(y, groups)
        if not ax.yaxis_inverted():
            ax.invert_yaxis()
        ax.set_title(title, color=INK, fontsize=9.5, loc="left")
        ax.set_xlabel("điểm %", color=INK)
        _style(ax)
        lo, hi = ax.get_xlim()
        ax.set_xlim(lo, hi + (hi - lo) * 0.18)
    axes[0].legend(frameon=False, fontsize=8, loc="lower right", labelcolor=INK)
    fig.suptitle("Bỏ từng nhóm đặc trưng rồi fit lại — tập val 2016 H1 (số dương = bỏ nhóm làm kém đi)",
                 color=INK, fontsize=11, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def plot_flip_accuracy(acc: pd.DataFrame, chosen_name: str, path: Path) -> None:
    models = ("old_locked_histgb", chosen_name)
    labels = ("HistGB cũ (đã khóa)", "Mô hình đổi trạng thái")
    cats = ("switch_up", "switch_down", "switch_all")
    cat_vi = ("Giờ lên", "Giờ xuống", "Mọi giờ đổi")
    test = acc[acc["split"] == "test"]
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    x = np.arange(len(cats))
    w = 0.36
    for i, (model, label) in enumerate(zip(models, labels)):
        vals = [100 * float(test[(test["model"] == model) & (test["hours"] == c)]["accuracy"].iloc[0]) for c in cats]
        bars = ax.bar(x + (i - 0.5) * w, vals, width=w - 0.04, color=SERIES[i], label=label)
        for bar, v in zip(bars, vals):
            ax.text(bar.get_x() + bar.get_width() / 2, v + 1, f"{v:.1f}%", ha="center", fontsize=8, color=INK)
    n = {c: int(test[(test["model"] == models[0]) & (test["hours"] == c)]["n"].iloc[0]) for c in cats}
    ax.set_xticks(x, [f"{v}\n(n = {n[c]:,})".replace(",", ".") for v, c in zip(cat_vi, cats)])
    ax.set_ylabel("Tỉ lệ đúng (%)", color=INK)
    ax.set_ylim(0, 100)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=INK_2, labelcolor=INK)
    ax.set_title("Tỉ lệ đúng ở giờ đổi trạng thái, test 2016 H2", color=INK, fontsize=11, loc="left")
    ax.legend(frameon=False, fontsize=8, loc="upper right", labelcolor=INK)
    fig.text(0.01, 0.01, "Persistence đúng 0% ở các giờ này theo định nghĩa.", fontsize=7, color=INK_2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, dpi=160)
    plt.close(fig)


def plot_bootstrap(ci: dict, path: Path) -> None:
    comp = ci["comparisons"]
    items = [
        ("v3_flip_minus_old_locked_histgb", "f1", "ΔF1 (mới − cũ)"),
        ("v3_flip_minus_old_locked_histgb", "switch_accuracy", "Δ đúng giờ đổi (mới − cũ)"),
        ("v3_flip_minus_old_locked_histgb", "switch_up_accuracy", "Δ đúng giờ lên"),
        ("v3_flip_minus_old_locked_histgb", "switch_down_accuracy", "Δ đúng giờ xuống"),
    ]
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    for i, (key, metric, label) in enumerate(items):
        entry = comp[key][metric]
        lo, hi = entry["ci"]
        ax.plot([100 * lo, 100 * hi], [i, i], color=SERIES[0], linewidth=2, solid_capstyle="round")
        ax.plot([100 * entry["point"]], [i], "o", color=SERIES[0], markersize=7, markeredgecolor="white")
        ax.text(100 * hi + 0.3, i, f"{100 * entry['point']:+.2f} [{100 * lo:+.2f}; {100 * hi:+.2f}]",
                va="center", fontsize=8, color=INK)
    ax.axvline(0, color=INK_2, linewidth=0.8)
    ax.set_yticks(range(len(items)), [lbl for _, _, lbl in items])
    ax.invert_yaxis()
    ax.set_xlabel("Điểm phần trăm, khoảng tin cậy 95% bootstrap theo ngày", color=INK)
    ax.set_title("Chênh lệch trên test 2016 H2", color=INK, fontsize=11, loc="left")
    _style(ax)
    xmin, xmax = ax.get_xlim()
    ax.set_xlim(xmin, xmax + (xmax - xmin) * 0.45)
    span = (pd.Timestamp(ci["last_day"]) - pd.Timestamp(ci["first_day"])).days + 1
    gap = f"; {span - ci['n_blocks']} ngày trong kỳ không có dòng nào" if span > ci["n_blocks"] else ""
    fig.text(0.01, 0.01, f"{ci['n_resamples']:,} lần lấy lại {ci['n_blocks']} ngày; mỗi ngày mang mọi trạm-giờ của ngày đó"
             f"{gap}.", fontsize=7, color=INK_2)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(path, dpi=160)
    plt.close(fig)


def redraw_figures(out_dir: Path, fig_dir: Path) -> None:
    """Figures from the saved tables only (no model is fit, nothing is scored)."""
    groups_table = pd.read_csv(out_dir / "importance_groups.csv")
    plot_importance_main(groups_table, fig_dir / "importance_groups_main.png")
    plot_importance_detail(groups_table, fig_dir / "importance_groups_detail.png")
    plot_drop_group(pd.read_csv(out_dir / "drop_group.csv"), fig_dir / "drop_group.png")
    boot = out_dir / "bootstrap_ci.json"
    if boot.is_file():
        ci = json.loads(boot.read_text(encoding="utf-8"))
        plot_bootstrap(ci, fig_dir / "bootstrap_delta.png")
        chosen_name = f"flip_{ci['v3_flip_family']}"
        plot_flip_accuracy(pd.read_csv(out_dir / "flip_accuracy.csv"), chosen_name, fig_dir / "flip_accuracy_test.png")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def zone_switch_counts(state, y, mask, preds: dict[str, np.ndarray] | None = None) -> dict[str, Any]:
    """Switch hours inside / outside the zone per side (outside = certain misses for a zoned model)."""
    s = np.asarray(state, dtype=int)
    yy = np.asarray(y, dtype=int)
    m = np.asarray(mask, dtype=bool)
    sw = yy != s
    out: dict[str, Any] = {}
    for side, rows in (("up", sw & (s == 0)), ("down", sw & (s == 1)), ("all", sw)):
        entry = {"switches": int(rows.sum()), "inside_zone": int((rows & m).sum()), "outside_zone": int((rows & ~m).sum())}
        entry["share_outside"] = entry["outside_zone"] / entry["switches"] if entry["switches"] else float("nan")
        for name, pred in (preds or {}).items():
            ok = np.asarray(pred, dtype=int) == yy
            entry[f"{name}_correct_inside"] = int((rows & m & ok).sum())
            entry[f"{name}_correct_outside"] = int((rows & ~m & ok).sum())
        out[side] = entry
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--val-only", action="store_true", help="stop before anything reads the test half-year")
    parser.add_argument("--out-dir", type=Path, default=OUT, help="artifact folder (default: %(default)s)")
    parser.add_argument("--model-dir", type=Path, default=MODEL_DIR, help="bundle folder (default: %(default)s)")
    parser.add_argument("--figures-only", action="store_true",
                        help="redraw figures from the saved CSV/JSON in --out-dir; fits and scores nothing")
    parser.add_argument("--feature-set", choices=FEATURE_SETS, default="base",
                        help="base = FLIP_FEATURE_COLS; sentinel = + H3a sentinel group (both rings, "
                             "north-wind flag 2.0 m/s). With sentinel, --out-dir and --model-dir must not be "
                             "the deployed folders unless --deploy-sentinel is given")
    parser.add_argument("--variant", choices=VARIANTS, action="append",
                        help="fit only these variants (repeatable; default: all four, chosen by VARIANT_RULE)")
    parser.add_argument("--deploy-sentinel", action="store_true",
                        help="allow --feature-set sentinel to write the deployed folders (only after the round-2 "
                             "rule in flip.SENTINEL_ADOPT_RULE said ADOPT_SENTINEL)")
    parser.add_argument("--train-fraction", type=float, default=1.0,
                        help="smoke runs only: keep this share of train rows (never for published outputs)")
    args = parser.parse_args()
    t0 = time.time()
    out_dir = args.out_dir.resolve()
    fig_dir = out_dir / "figures"
    model_dir = args.model_dir.resolve()
    smoke = args.train_fraction < 1.0
    if smoke and (out_dir == OUT.resolve() or model_dir == MODEL_DIR.resolve()):
        raise SystemExit("--train-fraction < 1 must write to a scratch --out-dir and --model-dir")
    if smoke and not args.val_only:
        raise SystemExit("--train-fraction < 1 is for code-path checks and must run with --val-only")
    feature_cols = list(flip_feature_cols(args.feature_set))
    if (args.feature_set == "sentinel" and not args.deploy_sentinel
            and (out_dir == OUT.resolve() or model_dir == MODEL_DIR.resolve())):
        raise SystemExit("--feature-set sentinel writes to the deployed v3_flip folders only with --deploy-sentinel; "
                         "pass a scratch --out-dir and --model-dir (or use scripts/run_sentinel_downstream.py)")
    variants = tuple(v for v in VARIANTS if not args.variant or v in args.variant)
    for folder in (out_dir, fig_dir, model_dir):
        folder.mkdir(parents=True, exist_ok=True)
    if args.figures_only:
        redraw_figures(out_dir, fig_dir)
        _log("figures redrawn from saved artifacts", t0)
        return

    matrix = pd.read_parquet(MATRIX)
    labeled = add_alert_target(matrix, horizon=1)
    del matrix

    # 1. old model
    old = reproduce_old(labeled, out_dir, t0)

    # 2. features + purge
    _log("flip features", t0)
    stations = pd.read_csv(STATIONS)
    wind = pd.read_parquet(WIND)
    wind["event_time_local"] = pd.to_datetime(wind["event_time_local"])
    labeled["_proba_locked"] = old["proba_locked"]
    labeled["_pred_locked"] = old["pred_locked"]
    frame = add_flip_features(labeled, stations, wind)
    del labeled
    keep = purge_to_split(frame)
    purge_counts = {
        sp: {"rows": int((frame["split"] == sp).sum()), "dropped": int(((frame["split"] == sp) & ~keep).sum())}
        for sp in ("train", "val", "test")
    }
    frame = frame.loc[keep].reset_index(drop=True)
    _log(f"purged: {purge_counts}", t0)
    if args.feature_set == "sentinel":
        from src.regional.features import load_beijing_reference, load_regional_weather

        _log("sentinel group (H3a), joined at the origin hour t", t0)
        frame = add_sentinel_features(frame, load_regional_weather(), load_beijing_reference())
    if smoke:
        rng = np.random.default_rng(0)
        is_train = (frame["split"] == "train").to_numpy()
        drop_rows = is_train & (rng.random(len(frame)) > args.train_fraction)
        frame = frame.loc[~drop_rows].reset_index(drop=True)
        _log(f"SMOKE: kept {args.train_fraction:.0%} of train rows", t0)

    split = frame["split"].astype(str).to_numpy()
    train = split == "train"
    val = split == "val"
    test = split == "test"
    pm = frame["pm25_ug_m3"].to_numpy(dtype=float)
    state = state_now(pm)
    y = frame[ALERT_TARGET_COL].to_numpy(dtype=int)
    switch = switch_label(state, y)
    x = flip_feature_frame(frame, feature_cols)
    proba_old = frame["_proba_locked"].to_numpy(dtype=float)
    pred_old = frame["_pred_locked"].to_numpy(dtype=int)

    # Zone: re-derived from train rows only; must equal the constant written before scoring.
    zone_found = choose_zone(pm, y, split)
    zone_ok = (zone_found["low"], zone_found["high"]) == tuple(FLIP_ZONE)
    if not zone_ok and not smoke:
        raise SystemExit(f"zone on train {zone_found} != FLIP_ZONE {FLIP_ZONE}; stop before any scoring")
    zone_mask = in_zone(pm, FLIP_ZONE)
    bands = [*ZONE_REFERENCE_BANDS, ("up", FLIP_ZONE[0], 115.0), ("down", 115.0, FLIP_ZONE[1])]
    zone_info: dict[str, Any] = {
        "rule": ZONE_RULE,
        "zone": list(FLIP_ZONE),
        "recomputed_on_train": zone_found,
        "matches_constant": bool(zone_ok),
        "train_table": zone_table(pm[train], y[train], bands).to_dict("records"),
        "val_switches": zone_switch_counts(state[val], y[val], zone_mask[val], {"old_locked_histgb": pred_old[val]}),
    }
    _write_json(out_dir / "zone.json", zone_info)
    _log(f"zone {FLIP_ZONE} (train re-derivation matches: {zone_ok})", t0)

    old_val_f1 = float(f1_score(y[val], pred_old[val]))

    # Old procedure refit on the purged rows (same training rows as the new model).
    _log("old procedure refit on purged rows", t0)
    old_purged = run_histgb(frame, feature_cols=list(FEATURE_COLS))

    # 3. four variants (main family), τ and w on validation
    fits: dict[str, dict[str, Any]] = {}
    candidates: list[dict[str, Any]] = []
    tau_tables = []
    for variant in variants:
        for w in ([None] if variant.startswith("p1") else list(SWITCH_WEIGHT_GRID)):
            name = candidate_name(variant, w)
            _log(f"fit {name}", t0)
            fit = tune_on_val(fit_variant(MAIN_FAMILY, variant, w, x, state, y, train, val, zone_mask), state, y, val)
            fit["name"] = name
            fits[name] = fit
            row = {"name": name, **candidate_row(fit, y, val, old_val_f1)}
            candidates.append(row)
            grid = fit["tau_grid"].copy()
            grid.insert(0, "candidate", name)
            tau_tables.append(grid)
            _log(f"  {name}: τ {fit['tau_up']:.2f}/{fit['tau_down']:.2f} val F1 {fit['val_f1']:.6f} "
                 f"switch acc {row['val_switch_accuracy']:.4f} (up {row['val_switch_up_accuracy']:.4f}, "
                 f"down {row['val_switch_down_accuracy']:.4f}) FA {row['val_false_alarms']}", t0)
    best_in_variant: dict[str, dict[str, Any] | None] = {}
    for variant in variants:
        try:
            best_in_variant[variant] = dict(choose_variant([c for c in candidates if c["variant"] == variant], old_val_f1))
        except ValueError:
            best_in_variant[variant] = None
    for c in candidates:
        b = best_in_variant[c["variant"]]
        c["best_in_variant"] = bool(b is not None and b["name"] == c["name"])
    finalists = [b for b in best_in_variant.values() if b is not None]
    chosen_row = dict(choose_variant(finalists, old_val_f1))
    for c in candidates:
        c["chosen"] = c["name"] == chosen_row["name"]
    chosen = fits[chosen_row["name"]]
    chosen_zone = FLIP_ZONE if chosen["variant"].endswith("_zone") else None
    _log(f"chosen variant: {chosen['name']}", t0)
    pd.concat(tau_tables, ignore_index=True).to_csv(out_dir / "tau_grid_val.csv", index=False)
    pd.DataFrame([{k: v for k, v in c.items() if k != "train_rows"} for c in candidates]).to_csv(
        out_dir / "variants_val.csv", index=False)

    # Reference families under the chosen variant (validation only, never test).
    refs: dict[str, dict[str, Any]] = {}
    for family in REFERENCE_FAMILIES:
        _log(f"reference family {family} ({chosen['name']})", t0)
        refs[family] = tune_on_val(
            fit_variant(family, chosen["variant"], chosen["w"], x, state, y, train, val, zone_mask), state, y, val)

    level = choose_level_cut(pm[val], y[val])
    level["grid"].to_csv(out_dir / "level_rule_grid_val.csv", index=False)
    pred_level = (pm >= level["cut"]).astype(int)

    # Bundle — written before any test score is computed.
    bundle = build_bundle(
        family=MAIN_FAMILY,
        up_model=chosen["up"],
        down_model=chosen["down"],
        tau_up=chosen["tau_up"],
        tau_down=chosen["tau_down"],
        feature_cols=chosen["feature_cols"],
        variant=chosen["variant"],
        zone=chosen_zone,
        switch_weight=chosen["w"],
        extra={
            "tau_rule": TAU_RULE,
            "variant_rule": VARIANT_RULE,
            "zone_rule": ZONE_RULE,
            "feature_set": args.feature_set,
            "trained_on": "train 2013-03-01..2015-12-31, purged with rows_inside_split(label_hours=1)",
            "val_f1": chosen["val_f1"],
        },
    )
    save_flip_bundle(bundle, model_dir / "flip_bundle.joblib")
    ref_rows = [{"name": f"flip_{fam}", **{k: v for k, v in candidate_row(f, y, val, old_val_f1).items()},
                 "info": f["info"]} for fam, f in refs.items()]
    selection = {
        "variant_rule": VARIANT_RULE,
        "tau_rule": TAU_RULE,
        "tau_grid": list(TAU_GRID),
        "switch_weight_grid": list(SWITCH_WEIGHT_GRID),
        "main_family": MAIN_FAMILY,
        "old_locked_val_f1": old_val_f1,
        "f1_margin": F1_NON_INFERIORITY,
        "candidates": candidates,
        "best_in_variant": best_in_variant,
        "chosen": chosen_row,
        "chosen_variant": chosen["variant"],
        "chosen_switch_weight": chosen["w"],
        "chosen_family": MAIN_FAMILY,
        "zone": {"rule": ZONE_RULE, "bounds": list(FLIP_ZONE), "applied": chosen_zone is not None},
        "reference_families": ref_rows,
        "tree_depth_rule": TREE_DEPTH_RULE,
        "level_rule": {"rule": LEVEL_RULE, "grid": list(LEVEL_RULE_GRID), "cut": level["cut"], "val_f1": level["f1"]},
        "old_purged_refit_cutoff": old_purged.threshold,
        "purge": purge_counts,
        "feature_set": args.feature_set,
    }
    _write_json(out_dir / "val_selection.json", selection)
    metadata = {
        "model_version": MODEL_VERSION,
        "task": "binary classification — PM2.5(t+1h) >= 115 ug/m3, decided as persistence + learned switch",
        "family": MAIN_FAMILY,
        "variant": chosen["variant"],
        "variant_label": VARIANT_LABELS[chosen["variant"]],
        "zone": None if chosen_zone is None else list(chosen_zone),
        "switch_weight": chosen["w"],
        "tau_up": chosen["tau_up"],
        "tau_down": chosen["tau_down"],
        "alert_threshold": ALERT_THRESHOLD,
        "horizon_hours": 1,
        "feature_set": args.feature_set,
        "feature_cols": chosen["feature_cols"],
        "flip_extra_features": list(FLIP_EXTRA_FEATURES),
        "histgb_params": HISTGB_PARAMS,
        "logreg_params": LOGREG_PARAMS,
        "rules": {"tau": TAU_RULE, "variant": VARIANT_RULE, "zone": ZONE_RULE, "tree_depth": TREE_DEPTH_RULE,
                  "level": LEVEL_RULE, "verdict": VERDICT_RULE},
        "train_rows": chosen["info"],
        "purge": purge_counts,
        "selection": [{k: v for k, v in c.items()} for c in candidates],
        "interface": {
            "features": "src.classification.flip.add_flip_features(df, stations, wind)",
            "load": "src.classification.flip.load_flip_bundle()",
            "predict": "src.classification.flip.predict_flip(bundle, df) -> (pred, p_switch); "
                       "outside bundle['zone'] p_switch = 0 and pred = s_t",
            "state": "s_t = 1[pm25_ug_m3 >= 115]",
            "p2_down_side": "for P2 bundle['down'] is ComplementModel(model): P(switch down) = 1 − P(alert)",
        },
        "sources": {
            "matrix": _rel(MATRIX),
            "stations": _rel(STATIONS),
            "wind": _rel(WIND),
        },
        "created_at": _utc_now(),
        "train_fraction": args.train_fraction,
        "test_scored": False,
    }
    _write_json(model_dir / "metadata.json", metadata)
    _log("bundle + metadata written", t0)

    # 4. importance and drop-group (validation)
    groups_table, features_table = run_importance(
        frame, x, state, y, val, chosen, chosen["tau_up"], chosen["tau_down"], old["locked"], t0
    )
    groups_table.to_csv(out_dir / "importance_groups.csv", index=False)
    features_table.to_csv(out_dir / "importance_features.csv", index=False)
    plot_importance_main(groups_table, fig_dir / "importance_groups_main.png")
    plot_importance_detail(groups_table, fig_dir / "importance_groups_detail.png")
    full_val = {"pred_val": chosen["pred"][val], "p_val": chosen["p_switch"][val],
                "tau_up": chosen["tau_up"], "tau_down": chosen["tau_down"]}
    drop = run_drop_group(frame, x, state, y, switch, train, val, chosen, full_val, old_purged, t0)
    drop.to_csv(out_dir / "drop_group.csv", index=False)
    plot_drop_group(drop, fig_dir / "drop_group.png")

    # Metrics. Test is scored for the chosen model and the baselines only, once, below.
    preds: dict[str, tuple[np.ndarray, np.ndarray | None, dict]] = {
        "persistence": (state, None, {"rule": "pm25(t) >= 115"}),
        "level_rule": (pred_level, None, {"cut": level["cut"]}),
        "old_locked_histgb": (pred_old, proba_old, {"cutoff": float(old["locked"]["probability_cutoff"])}),
        "old_histgb_purged_refit": (old_purged.pred, old_purged.proba, {"cutoff": old_purged.threshold}),
        "flip_histgb": (chosen["pred"], alert_proba_from_flip(state, chosen["p_switch"]),
                        {"tau_up": chosen["tau_up"], "tau_down": chosen["tau_down"], "is_v3_flip": True,
                         "variant": chosen["variant"], "switch_weight": chosen["w"]}),
    }
    val_only_preds: dict[str, tuple[np.ndarray, np.ndarray | None, dict]] = {}
    for name, fit in fits.items():
        val_only_preds[name] = (fit["pred"], alert_proba_from_flip(state, fit["p_switch"]),
                                {"tau_up": fit["tau_up"], "tau_down": fit["tau_down"], "variant": fit["variant"],
                                 "switch_weight": fit["w"], "is_v3_flip": name == chosen["name"]})
    for fam, fit in refs.items():
        val_only_preds[f"flip_{fam}"] = (fit["pred"], alert_proba_from_flip(state, fit["p_switch"]),
                                         {"tau_up": fit["tau_up"], "tau_down": fit["tau_down"],
                                          "variant": fit["variant"], "switch_weight": fit["w"], "is_v3_flip": False})

    metric_rows = []
    acc_rows = []
    splits_to_score = ("val",) if args.val_only else ("val", "test")
    for name, (pred, proba, extra) in list(preds.items()) + list(val_only_preds.items()):
        for sp in (splits_to_score if name in preds else ("val",)):
            m = split == sp
            metric_rows.append(score_rows(name, sp, state[m], y[m], pred[m], None if proba is None else proba[m], extra))
            acc_rows.extend(flip_accuracy_rows(name, sp, state[m], y[m], pred[m]))
    metrics = pd.DataFrame(metric_rows)
    acc = pd.DataFrame(acc_rows)
    metrics.to_csv(out_dir / "metrics.csv", index=False)
    acc.to_csv(out_dir / "flip_accuracy.csv", index=False)

    if args.val_only:
        _log("--val-only: stopped before test", t0)
        return

    # 5. test (scored once above) + bootstrap
    _log("day-block bootstrap on test", t0)
    boot_preds = {name: pred[test] for name, (pred, _, _) in preds.items() if name != "flip_histgb"}
    boot_preds["v3_flip"] = chosen["pred"][test]
    pairs = [
        ("v3_flip", "old_locked_histgb"),
        ("v3_flip", "persistence"),
        ("v3_flip", "old_histgb_purged_refit"),
        ("v3_flip", "level_rule"),
        ("old_locked_histgb", "persistence"),
    ]
    ci = paired_day_bootstrap(
        frame.loc[test, "event_time_local"], state[test], y[test], boot_preds, pairs,
        n_resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED,
    )
    main_cmp = ci["comparisons"]["v3_flip_minus_old_locked_histgb"]
    ci["v3_flip_family"] = MAIN_FAMILY
    ci["v3_flip_variant"] = chosen["variant"]
    ci["v3_flip_switch_weight"] = chosen["w"]
    ci["v3_flip_zone"] = None if chosen_zone is None else list(chosen_zone)
    ci["headline_metric"] = "switch_accuracy (split switch_up_accuracy / switch_down_accuracy)"
    ci["verdict_rule"] = VERDICT_RULE
    ci["verdict"] = verdict(main_cmp["f1"]["ci"], main_cmp["switch_accuracy"]["ci"])
    ci["switch_gain_ci_above_zero"] = bool(main_cmp["switch_accuracy"]["ci"][0] > 0)
    zone_test = zone_switch_counts(state[test], y[test], zone_mask[test],
                                   {"v3_flip": chosen["pred"][test], "old_locked_histgb": pred_old[test]})
    ci["switches_outside_zone"] = {"zone": list(FLIP_ZONE), "zone_applied": chosen_zone is not None, **zone_test}
    ci["mcnemar_hourly_for_reference"] = {
        "note": "treats every test station-hour as independent; not used for the decision",
        "v3_flip_vs_old_locked": mcnemar(y[test], chosen["pred"][test], pred_old[test]),
        "v3_flip_vs_persistence": mcnemar(y[test], chosen["pred"][test], state[test]),
        "old_locked_vs_persistence": mcnemar(y[test], pred_old[test], state[test]),
    }
    _write_json(out_dir / "bootstrap_ci.json", ci)
    zone_info["test_switches"] = zone_test
    _write_json(out_dir / "zone.json", zone_info)
    plot_bootstrap(ci, fig_dir / "bootstrap_delta.png")
    plot_flip_accuracy(acc, "flip_histgb", fig_dir / "flip_accuracy_test.png")

    # Predictions for the warehouse/web step (same columns as before, plus in_zone at the end).
    out_pred = pd.DataFrame(
        {
            "station_key": frame["station_key"].astype("int32"),
            "event_time_local": pd.to_datetime(frame["event_time_local"]),
            "target_time_local": pd.to_datetime(frame["target_time_local"]),
            "split": frame["split"].astype(str),
            "pm25_ug_m3": frame["pm25_ug_m3"].astype(float),
            "s_t": state.astype("int8"),
            "y_alert": y.astype("int8"),
            "pred": chosen["pred"].astype("int8"),
            "p_switch": chosen["p_switch"].astype(float),
            "pred_old": pred_old.astype("int8"),
            "proba_old": proba_old.astype(float),
            "model_version": MODEL_VERSION,
            "horizon_h": np.int8(1),
            # PM2.5(t) ∈ FLIP_ZONE, whether or not the chosen variant uses the zone.
            "in_zone": zone_mask.astype("int8"),
        }
    )
    out_pred.to_parquet(out_dir / "predictions_v3_flip.parquet", index=False)

    test_row = metrics[(metrics["model"] == "flip_histgb") & (metrics["split"] == "test")].iloc[0].to_dict()
    metadata["test_scored"] = True
    metadata["test_metrics"] = {k: test_row[k] for k in (
        "f1", "precision", "recall", "false_alarms", "onsets_detected", "onsets", "switch_accuracy",
        "switch_up_accuracy", "switch_down_accuracy", "stay_accuracy")}
    metadata["verdict"] = ci["verdict"]
    metadata["test_scored_at"] = _utc_now()
    _write_json(model_dir / "metadata.json", metadata)
    _log(f"done. verdict {ci['verdict']}", t0)


if __name__ == "__main__":
    main()

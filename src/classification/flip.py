"""State-switch ("flip") model for the t+1 PM2.5 alert (plan v3, §4).

The label, split and score stay the published ones: ``y_alert`` = 1 when
PM2.5(t+1) ≥ 115 µg/m³. Only the way the decision is built changes.

    s_t = 1[PM2.5(t) ≥ 115]        state now (persistence)
    up   model: rows with s_t = 0, learns P(y_alert = 1)  = P(switch up)
    down model: rows with s_t = 1, learns P(y_alert = 0)  = P(switch down)
    ŷ = s_t       when P(switch) < τ for that side
    ŷ = 1 − s_t   otherwise

Four variants are compared on validation (VARIANTS, VARIANT_RULE): the two-model
form above (P1) or one model on every hour with switch hours up-weighted in fit
(P2, down side = 1 − P(alert)), each with or without the near-threshold zone
FLIP_ZONE (chosen on train). Outside the zone the forecast is s_t. The bundle
records ``variant``, ``zone`` and ``switch_weight``; :func:`predict_flip` applies them.

Every feature is read at the origin hour t or earlier. When the quality monitor
(H1) replaces a suspect PM2.5(t), the caller writes the replacement into
``pm25_ug_m3`` before :func:`add_flip_features` and :func:`predict_flip`; the
state, the distance to the threshold and the momentum then follow it.

The constants in the block below are the pre-registered rules. They were
written before the first run that scored the test half-year and must not be
changed after looking at test or at 2016-12-20.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier

from src.classification.constants import (
    ALERT_TARGET_COL,
    ALERT_THRESHOLD,
    RANDOM_STATE,
    TREE_DEPTH_GRID,
    TREE_MIN_SAMPLES_LEAF,
)
from src.forecasting.constants import FEATURE_COLS_V2
from src.forecasting.models import HISTGB_CAT_COLS
from src.forecasting.spatial_calendar import SPATIAL_FEATURES, add_spatial_features
from src.forecasting.upwind import UPWIND_FEATURES, add_upwind_features
from src.regional.constants import CHOSEN_NORTH_WIND_THRESHOLD_M_S, CHOSEN_RINGS
from src.regional.features import add_regional_features, regional_feature_columns

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BUNDLE_PATH = ROOT / "models" / "pm25_alert_v3_flip" / "flip_bundle.joblib"
STATION_MAP_PATH = ROOT / "data" / "clustering" / "station_cluster_assignment.csv"

# --------------------------------------------------------------------------
# Pre-registered rules (fixed before any test-set run).
# --------------------------------------------------------------------------
MODEL_VERSION = "v3_flip"
FLIP_THRESHOLD = float(ALERT_THRESHOLD)  # 115 µg/m³, same as the published label
FLIP_HORIZON_HOURS = 1
FLIP_LABEL_HOURS = 1  # rows_inside_split(label_hours=1) on every new fit

GAP_FEATURE = "pm25_gap_to_threshold"  # 115 − PM2.5(t)
# Δ1h is the existing ``pm25_delta_1``; add_flip_features re-derives it from
# pm25_ug_m3 − pm25_lag_1 (bit-identical on the published matrix).
DELTA_1H = "pm25_delta_1"
MOMENTUM_FEATURES: tuple[str, ...] = (DELTA_1H, "pm25_delta_3", "pm25_delta_6")
MOMENTUM_LAGS = {"pm25_delta_1": 1, "pm25_delta_3": 3, "pm25_delta_6": 6}

# Columns add_flip_features creates. No PBL (branch closed).
FLIP_EXTRA_FEATURES: tuple[str, ...] = (
    *SPATIAL_FEATURES,
    *UPWIND_FEATURES,
    GAP_FEATURE,
    "pm25_delta_3",
    "pm25_delta_6",
)
FLIP_FEATURE_COLS: tuple[str, ...] = (*FEATURE_COLS_V2, *FLIP_EXTRA_FEATURES)

FAMILIES: tuple[str, ...] = ("histgb", "logreg", "tree")  # also the tie order
FAMILY_LABELS = {
    "histgb": "HistGB đổi trạng thái",
    "logreg": "Logistic đổi trạng thái",
    "tree": "Cây quyết định đổi trạng thái",
}

# Same boosting settings as the published alert model (src/classification/models.py).
HISTGB_PARAMS: dict[str, Any] = {
    "max_depth": 8,
    "max_iter": 200,
    "learning_rate": 0.08,
    "min_samples_leaf": 40,
    "l2_regularization": 0.1,
}
LOGREG_PARAMS: dict[str, Any] = {"C": 1.0, "max_iter": 3000}
LOGREG_ONEHOT_COLS: tuple[str, ...] = HISTGB_CAT_COLS
FLIP_TREE_DEPTH_GRID: tuple[int, ...] = TREE_DEPTH_GRID
FLIP_TREE_MIN_SAMPLES_LEAF = TREE_MIN_SAMPLES_LEAF

# τ_up and τ_down: joint grid, chosen on validation by overall alert F1.
# 0.05 … 0.95, plus 0.97–0.99: switch-weighted P2 models (w up to 20) shift P(alert) up, so
# their F1-optimal τ sits near the top (added before the full run, after a 10%-train val-only smoke run).
TAU_GRID: tuple[float, ...] = (*(round(0.05 * i, 2) for i in range(1, 20)), 0.97, 0.98, 0.99)
TAU_RULE = (
    "Joint grid TAU_GRID × TAU_GRID on validation. Highest overall alert F1 "
    "(rounded to 6 decimals); ties → smallest |τ_up − 0.5| + |τ_down − 0.5|, "
    "then the larger τ_up, then the larger τ_down."
)
TREE_DEPTH_RULE = (
    "Depth of each side's tree chosen on that side's validation rows by average "
    "precision of the switch class; ties → the shallower tree."
)
FAMILY_RULE = (
    "The v3_flip model is the family with the highest validation overall F1 at "
    "its own validation τ pair (rounded to 6 decimals); ties follow FAMILIES order "
    "(histgb, logreg, tree). Test is not read."
)

# Sentinel group (H3a regional weather, "Trạm gác ngoài Bắc Kinh"): every column of
# both rings, as the H3a ablation decided (KEEP_FAR), strong-north-wind flag at the
# val-chosen 2.0 m/s. Joined on the origin hour t only (add_sentinel_features).
SENTINEL_RINGS: tuple[str, ...] = CHOSEN_RINGS
SENTINEL_NORTH_WIND_THRESHOLD_M_S = CHOSEN_NORTH_WIND_THRESHOLD_M_S
SENTINEL_FEATURES: tuple[str, ...] = regional_feature_columns(SENTINEL_RINGS)
FEATURE_SETS: tuple[str, ...] = ("base", "sentinel")

# Round 2 ablation (base vs +sentinel, variant p1_nozone, same τ grid and TAU_RULE).
# Written before the +sentinel model was scored on validation; test is read only
# when the rule says ADOPT, and then once.
SENTINEL_ABLATION_VARIANT = "p1_nozone"
SENTINEL_ADOPT_RULE = (
    "Both feature sets fit the chosen variant (p1_nozone) on the same purged train rows; "
    "τ_up/τ_down by TAU_RULE on validation for each. ADOPT +sentinel only if, on validation: "
    "(1) its F1 ≥ old locked model validation F1 − F1_NON_INFERIORITY (the VARIANT_RULE guard), "
    "(2) its switch-hour accuracy (all switches, rounded to 6 decimals) is higher than base, and "
    "(3) the 95% paired day-block bootstrap interval of Δ switch-hour accuracy (+sentinel − base, "
    "validation days) is above 0. Otherwise KEEP_BASE: the deployed v3_flip stays and test is not read "
    "for +sentinel."
)


def sentinel_adopt_decision(
    *,
    sentinel_val_f1: float,
    base_switch_accuracy: float,
    sentinel_switch_accuracy: float,
    delta_switch_ci: Sequence[float],
    old_val_f1: float,
    margin: float | None = None,
) -> dict[str, Any]:
    """Apply SENTINEL_ADOPT_RULE. Returns the decision and which condition held."""
    if margin is None:
        margin = F1_NON_INFERIORITY
    guard = float(sentinel_val_f1) >= float(old_val_f1) - float(margin)
    higher = round(float(sentinel_switch_accuracy), 6) > round(float(base_switch_accuracy), 6)
    ci_above = float(delta_switch_ci[0]) > 0
    return {
        "decision": "ADOPT_SENTINEL" if (guard and higher and ci_above) else "KEEP_BASE",
        "f1_guard": bool(guard),
        "switch_accuracy_higher": bool(higher),
        "delta_switch_ci_above_zero": bool(ci_above),
    }


def add_sentinel_features(df: pd.DataFrame, regional: pd.DataFrame, beijing: pd.DataFrame | None) -> pd.DataFrame:
    """Left-join SENTINEL_FEATURES on ``event_time_local`` (origin hour t).

    Each column at t is built from sentinel and Beijing hours ≤ t only
    (src/regional/features.py). Row order and count are kept.
    """
    out, group = add_regional_features(
        df, regional, beijing=beijing, rings=SENTINEL_RINGS,
        north_wind_threshold_m_s=SENTINEL_NORTH_WIND_THRESHOLD_M_S,
    )
    if tuple(group.columns) != SENTINEL_FEATURES:
        raise AssertionError("sentinel columns differ from SENTINEL_FEATURES")
    return out


def flip_feature_cols(feature_set: str = "base") -> tuple[str, ...]:
    """Model inputs for a feature set: ``base`` = FLIP_FEATURE_COLS, ``sentinel`` adds H3a columns."""
    if feature_set == "base":
        return FLIP_FEATURE_COLS
    if feature_set == "sentinel":
        return (*FLIP_FEATURE_COLS, *SENTINEL_FEATURES)
    raise ValueError(f"unknown feature set {feature_set!r}; expected one of {FEATURE_SETS}")


# Four variants (plan §4.2). P1 = two models (up / down) on their own side;
# P2 = one model on every hour (like the old one) with switch hours up-weighted
# by w in fit only. "_zone" = train and predict only inside FLIP_ZONE, persistence outside.
VARIANTS: tuple[str, ...] = ("p1_nozone", "p1_zone", "p2", "p2_zone")  # also the tie order
VARIANT_LABELS = {
    "p1_nozone": "Phương án 1 (hai mô hình), không vùng",
    "p1_zone": "Phương án 1 (hai mô hình), vùng gần ngưỡng",
    "p2": "Phương án 2 (một mô hình, tăng trọng số giờ đổi)",
    "p2_zone": "Phương án 2, vùng gần ngưỡng",
}
SWITCH_WEIGHT_GRID: tuple[float, ...] = (5.0, 10.0, 20.0)
MAIN_FAMILY = "histgb"  # the plan's main model; variants are compared with it
REFERENCE_FAMILIES: tuple[str, ...] = ("logreg", "tree")  # fitted for the chosen variant, validation only
VARIANT_RULE = (
    "Each variant (and each w of P2) gets τ_up/τ_down by TAU_RULE on validation. Eligible: "
    "validation F1 ≥ old locked model validation F1 − F1_NON_INFERIORITY. Among eligible ones the "
    "highest validation switch-hour accuracy (all switches, rounded to 6 decimals) wins; ties → "
    "higher validation F1, then VARIANTS order, then the smaller w. w of P2 / P2-zone is chosen by "
    "the same rule inside the variant. Test is not read."
)

# Level-rule baseline: alert when PM2.5(t) ≥ c, c chosen on validation F1.
LEVEL_RULE_GRID: tuple[float, ...] = (90, 95, 100, 105, 108, 110, 112, 115, 118, 120, 125, 130)
LEVEL_RULE = "Highest validation F1; ties → c closest to 115."

# Reading of the test bootstrap (fixed before the test run).
F1_NON_INFERIORITY = 0.005
VERDICT_RULE = (
    "Compare v3_flip with the locked old HistGB on the 2016 H2 test, day-block "
    "bootstrap 95% CI. BETTER_BOTH: ΔF1 CI > 0 and Δ switch-hour accuracy CI > 0. "
    "BETTER_ON_SWITCH_HOURS: Δ switch-hour accuracy CI > 0 and ΔF1 CI lower bound "
    f"≥ −{F1_NON_INFERIORITY}. WORSE: ΔF1 CI upper bound < −{F1_NON_INFERIORITY} "
    "or Δ switch-hour accuracy CI < 0. Otherwise NO_CLEAR_GAIN."
)


# Near-threshold zone (plan §4.2). Chosen on TRAIN only, per side, before any
# validation or test scoring: up works on PM2.5(t) ∈ [L, 115), down on [115, U);
# outside the zone the forecast is persistence. ``choose_zone`` re-derives the
# bounds and the run script stops if they differ from FLIP_ZONE.
ZONE_COVERAGE = 0.95
ZONE_STEP = 5.0  # candidate bounds are 115 ± 5k µg/m³
ZONE_RULE = (
    "On the purged TRAIN rows only. L = the largest 115 − 5k whose [L, 115) holds "
    f"≥ {ZONE_COVERAGE:.0%} of train up-switches; U = the smallest 115 + 5k whose "
    f"[115, U) holds ≥ {ZONE_COVERAGE:.0%} of train down-switches (narrowest bounds)."
)
# choose_zone on the 276,371 purged train rows (written 2026-12-11, before any val/test
# scoring of a zoned model): up [65, 115) holds 95.8% of 6,287 up-switches,
# down [115, 195) holds 95.0% of 6,177 down-switches.
FLIP_ZONE: tuple[float, float] = (65.0, 195.0)


# --------------------------------------------------------------------------
# State and features
# --------------------------------------------------------------------------
def state_now(pm25, threshold: float = FLIP_THRESHOLD) -> np.ndarray:
    """s_t = 1 when PM2.5(t) ≥ threshold. Missing PM2.5 is not allowed."""
    values = np.asarray(pm25, dtype=float)
    if np.isnan(values).any():
        raise ValueError("state_now needs PM2.5(t) on every row")
    return (values >= threshold).astype(int)


def switch_label(state, y_alert) -> np.ndarray:
    """1 when the next hour sits on the other side of the threshold."""
    return (np.asarray(y_alert, dtype=int) != np.asarray(state, dtype=int)).astype(int)


def in_zone(pm25, zone: Sequence[float] | None) -> np.ndarray:
    """True where PM2.5(t) ∈ [L, U). ``zone=None`` means every row (no zone)."""
    pm = np.asarray(pm25, dtype=float)
    if zone is None:
        return np.ones(len(pm), dtype=bool)
    lo, hi = float(zone[0]), float(zone[1])
    return (pm >= lo) & (pm < hi)


def choose_zone(
    pm25,
    y_alert,
    split,
    *,
    coverage: float = ZONE_COVERAGE,
    step: float = ZONE_STEP,
    threshold: float = FLIP_THRESHOLD,
) -> dict[str, Any]:
    """ZONE_RULE on the rows whose ``split`` is ``"train"``; other rows are ignored."""
    train = np.asarray(split).astype(str) == "train"
    pm = np.asarray(pm25, dtype=float)[train]
    y = np.asarray(y_alert, dtype=int)[train]
    s = state_now(pm, threshold)
    up_pm = pm[(s == 0) & (y == 1)]
    dn_pm = pm[(s == 1) & (y == 0)]
    if len(up_pm) == 0 or len(dn_pm) == 0:
        raise ValueError("train has no switch on one side")
    lo = threshold - step
    while lo > 0 and np.mean(up_pm >= lo) < coverage:
        lo -= step
    lo = max(lo, 0.0)
    hi = threshold + step
    while np.mean(dn_pm < hi) < coverage:
        hi += step
    return {
        "low": float(lo),
        "high": float(hi),
        "up_coverage": float(np.mean(up_pm >= lo)),
        "down_coverage": float(np.mean(dn_pm < hi)),
        "train_up_switches": int(len(up_pm)),
        "train_down_switches": int(len(dn_pm)),
    }


def zone_table(pm25, y_alert, bounds: Sequence[tuple[str, float, float]], threshold: float = FLIP_THRESHOLD) -> pd.DataFrame:
    """Per candidate band: share of same-side hours, share of that side's switches, switch rate inside."""
    pm = np.asarray(pm25, dtype=float)
    y = np.asarray(y_alert, dtype=int)
    s = state_now(pm, threshold)
    sw = y != s
    rows = []
    for side, lo, hi in bounds:
        same = s == (0 if side == "up" else 1)
        band = same & (pm >= lo) & (pm < hi)
        rows.append(
            {
                "side": side,
                "low": float(lo),
                "high": float(hi),
                "hours_in_band": int(band.sum()),
                "share_of_side_hours": float(band.sum() / same.sum()),
                "switches_in_band": int((band & sw).sum()),
                "share_of_side_switches": float((band & sw).sum() / (same & sw).sum()),
                "switch_rate_in_band": float((band & sw).sum() / band.sum()) if band.any() else float("nan"),
            }
        )
    return pd.DataFrame(rows)


def purge_to_split(frame: pd.DataFrame) -> np.ndarray:
    """Rows whose t+1 label stays inside the origin's split (rows_inside_split, label_hours = 1)."""
    from src.classification.label_window import PUBLISHED_SPLIT_ENDS, rows_inside_split

    deadline = frame["target_time_local"] if "target_time_local" in frame.columns else None
    keep = rows_inside_split(
        frame["event_time_local"],
        frame["split"],
        PUBLISHED_SPLIT_ENDS,
        label_hours=FLIP_LABEL_HOURS,
        deadline=deadline,
    )
    return np.asarray(keep, dtype=bool)


def load_station_names(path: Path | str = STATION_MAP_PATH) -> pd.DataFrame:
    names = pd.read_csv(path)[["station_key", "station_name"]].copy()
    names["station_key"] = names["station_key"].astype(int)
    names["station_name"] = names["station_name"].astype(str)
    return names.drop_duplicates("station_key")


def add_flip_features(
    df: pd.DataFrame,
    stations: pd.DataFrame,
    wind: pd.DataFrame,
    *,
    station_map: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Return a copy with every column in FLIP_EXTRA_FEATURES (fresh RangeIndex, same row order).

    * neighbours: ``add_spatial_features`` (3 nearest stations, IDW, clock lags
      0/1/3 h). The neighbour panel is built from the rows of ``df`` itself.
    * upwind: ``add_upwind_features`` with ``wind`` (station_name,
      event_time_local, azimuth_deg).
    * ``pm25_gap_to_threshold`` = 115 − PM2.5(t).
    * momentum: ``pm25_delta_1`` (re-derived), ``pm25_delta_3``, ``pm25_delta_6``
      = PM2.5(t) − PM2.5(t−k) from the row's own lag columns.

    ``station_name`` is added from ``station_cluster_assignment.csv`` when it is missing.
    """
    out = df.copy()
    if "station_name" not in out.columns:
        names = station_map if station_map is not None else load_station_names()
        names = names[["station_key", "station_name"]].copy()
        names["station_key"] = names["station_key"].astype(int)
        lookup = names.set_index("station_key")["station_name"]
        out["station_name"] = out["station_key"].astype(int).map(lookup)
        if out["station_name"].isna().any():
            missing = sorted(out.loc[out["station_name"].isna(), "station_key"].unique().tolist())
            raise KeyError(f"station_key without a station_name: {missing}")
    out, _ = add_spatial_features(out, stations)
    out = add_upwind_features(out, stations, wind)
    pm = out["pm25_ug_m3"].to_numpy(dtype=float)
    out[GAP_FEATURE] = FLIP_THRESHOLD - pm
    for col, lag in MOMENTUM_LAGS.items():
        out[col] = pm - out[f"pm25_lag_{lag}"].to_numpy(dtype=float)
    return out


def flip_feature_frame(df: pd.DataFrame, feature_cols: Sequence[str] = FLIP_FEATURE_COLS) -> pd.DataFrame:
    missing = [c for c in feature_cols if c not in df.columns]
    if missing:
        hint = " (call add_flip_features first)" if set(missing) & set(FLIP_EXTRA_FEATURES) else ""
        raise KeyError(f"Missing feature columns{hint}: {missing}")
    x = df.loc[:, list(feature_cols)].copy()
    for c in HISTGB_CAT_COLS:
        if c in x.columns:
            x[c] = x[c].astype(int)
    return x


# --------------------------------------------------------------------------
# Estimators
# --------------------------------------------------------------------------
def make_estimator(family: str, feature_cols: Sequence[str], *, tree_depth: int | None = None):
    cols = list(feature_cols)
    if family == "histgb":
        cat_idx = [cols.index(c) for c in HISTGB_CAT_COLS if c in cols]
        return HistGradientBoostingClassifier(
            **HISTGB_PARAMS,
            random_state=RANDOM_STATE,
            categorical_features=cat_idx if cat_idx else None,
        )
    if family == "logreg":
        cat = [c for c in LOGREG_ONEHOT_COLS if c in cols]
        num = [c for c in cols if c not in cat]
        transformers = []
        if cat:
            transformers.append(("cat", OneHotEncoder(handle_unknown="ignore"), cat))
        if num:
            transformers.append(
                (
                    "num",
                    Pipeline(
                        [
                            ("impute", SimpleImputer(strategy="median", add_indicator=True)),
                            ("scale", StandardScaler()),
                        ]
                    ),
                    num,
                )
            )
        return Pipeline(
            [
                ("prep", ColumnTransformer(transformers)),
                ("clf", LogisticRegression(**LOGREG_PARAMS, random_state=RANDOM_STATE)),
            ]
        )
    if family == "tree":
        if tree_depth is None:
            raise ValueError("tree family needs tree_depth")
        return DecisionTreeClassifier(
            criterion="entropy",
            max_depth=int(tree_depth),
            min_samples_leaf=FLIP_TREE_MIN_SAMPLES_LEAF,
            random_state=RANDOM_STATE,
        )
    raise ValueError(f"unknown family {family!r}")


def positive_proba(estimator, x: pd.DataFrame) -> np.ndarray:
    proba = estimator.predict_proba(x)
    classes = list(getattr(estimator, "classes_", [0, 1]))
    if 1 not in classes:
        return np.zeros(len(x), dtype=float)
    return proba[:, classes.index(1)].astype(float)


def switch_weights(y_alert, state, w: float) -> np.ndarray:
    """Training weight: w on switch hours (y ≠ s_t), 1 elsewhere. Used in fit only."""
    sw = np.asarray(y_alert, dtype=int) != np.asarray(state, dtype=int)
    return np.where(sw, float(w), 1.0)


def _fit(est, x: pd.DataFrame, y: np.ndarray, sample_weight: np.ndarray | None):
    if sample_weight is None:
        return est.fit(x, y)
    if isinstance(est, Pipeline):
        return est.fit(x, y, clf__sample_weight=np.asarray(sample_weight, dtype=float))
    return est.fit(x, y, sample_weight=np.asarray(sample_weight, dtype=float))


class ComplementModel:
    """Wraps a P(alert) model so that predict_proba gives P(alert = 0) as class 1.

    P2 has one model for every hour. Its down side is P(switch down) = 1 − P(alert),
    so the bundle keeps the up/down interface: up = model, down = ComplementModel(model).
    """

    classes_ = np.array([0, 1])

    def __init__(self, estimator):
        self.estimator = estimator

    def predict_proba(self, x):
        p1 = positive_proba(self.estimator, x)
        return np.column_stack([p1, 1.0 - p1])


def fit_side(
    family: str,
    x_train: pd.DataFrame,
    y_switch: np.ndarray,
    *,
    x_val: pd.DataFrame | None = None,
    y_val: np.ndarray | None = None,
    tree_depth: int | None = None,
    sample_weight: np.ndarray | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Fit one model of a family. Tree depth comes from validation AP (unweighted).

    ``sample_weight`` (P2) is passed to fit only; scoring and τ never see it.
    """
    cols = list(x_train.columns)
    info: dict[str, Any] = {"family": family, "n_train": int(len(x_train)), "train_positive": int(np.sum(y_switch))}
    if family == "tree" and tree_depth is None:
        if x_val is None or y_val is None:
            raise ValueError("tree depth search needs validation rows")
        search = []
        best = None
        for depth in FLIP_TREE_DEPTH_GRID:
            est = _fit(make_estimator("tree", cols, tree_depth=depth), x_train, y_switch, sample_weight)
            ap = float(average_precision_score(y_val, positive_proba(est, x_val)))
            search.append({"max_depth": int(depth), "val_average_precision": ap})
            if best is None or round(ap, 6) > round(best[0], 6):
                best = (ap, depth, est)
        info["depth_search_val"] = search
        info["tree_depth"] = int(best[1])
        return best[2], info
    est = _fit(make_estimator(family, cols, tree_depth=tree_depth), x_train, y_switch, sample_weight)
    if family == "tree":
        info["tree_depth"] = int(tree_depth)
    if family == "histgb":
        info["n_iter"] = int(getattr(est, "n_iter_", 0))
    return est, info


def switch_proba(up_model, down_model, x: pd.DataFrame, state: np.ndarray, active=None) -> np.ndarray:
    """P(switch) from the side that matches each row's state.

    ``active`` (bool per row, e.g. :func:`in_zone`): only those rows are scored; the
    others get P(switch) = 0, i.e. the forecast stays at s_t (persistence).
    """
    s = np.asarray(state, dtype=int)
    act = np.ones(len(x), dtype=bool) if active is None else np.asarray(active, dtype=bool)
    p = np.zeros(len(x), dtype=float)
    up = (s == 0) & act
    dn = (s == 1) & act
    if up.any():
        p[up] = positive_proba(up_model, x.loc[up])
    if dn.any():
        p[dn] = positive_proba(down_model, x.loc[dn])
    return p


def combine(state, p_switch, tau_up: float, tau_down: float) -> np.ndarray:
    """ŷ = s_t unless P(switch) reaches that side's τ, then ŷ = 1 − s_t."""
    s = np.asarray(state, dtype=int)
    p = np.asarray(p_switch, dtype=float)
    tau = np.where(s == 0, float(tau_up), float(tau_down))
    flip = p >= tau
    return np.where(flip, 1 - s, s).astype(int)


# --------------------------------------------------------------------------
# Validation choices
# --------------------------------------------------------------------------
def _side_counts(p: np.ndarray, y: np.ndarray, grid: Sequence[float], side: str) -> np.ndarray:
    """(len(grid), 3) array of alert TP, FP, FN contributed by one side at each τ."""
    out = np.zeros((len(grid), 3), dtype=np.int64)
    for i, tau in enumerate(grid):
        flip = p >= tau
        pred = flip.astype(int) if side == "up" else (~flip).astype(int)
        out[i, 0] = int(np.sum((pred == 1) & (y == 1)))
        out[i, 1] = int(np.sum((pred == 1) & (y == 0)))
        out[i, 2] = int(np.sum((pred == 0) & (y == 1)))
    return out


def choose_taus(state, y_alert, p_switch, grid: Sequence[float] = TAU_GRID) -> dict[str, Any]:
    """Joint τ_up × τ_down on one split by overall alert F1 (see TAU_RULE)."""
    s = np.asarray(state, dtype=int)
    y = np.asarray(y_alert, dtype=int)
    p = np.asarray(p_switch, dtype=float)
    grid = [float(t) for t in grid]
    up = _side_counts(p[s == 0], y[s == 0], grid, "up")
    dn = _side_counts(p[s == 1], y[s == 1], grid, "down")
    tp = up[:, None, 0] + dn[None, :, 0]
    fp = up[:, None, 1] + dn[None, :, 1]
    fn = up[:, None, 2] + dn[None, :, 2]
    denom = 2 * tp + fp + fn
    f1 = np.where(denom > 0, 2 * tp / np.maximum(denom, 1), 0.0)
    rows = []
    best_key = None
    best = None
    for i, tu in enumerate(grid):
        for j, td in enumerate(grid):
            value = float(f1[i, j])
            rows.append({"tau_up": tu, "tau_down": td, "f1": value, "tp": int(tp[i, j]), "fp": int(fp[i, j]), "fn": int(fn[i, j])})
            key = (round(value, 6), -(abs(tu - 0.5) + abs(td - 0.5)), tu, td)
            if best_key is None or key > best_key:
                best_key = key
                best = (tu, td, value)
    return {"tau_up": best[0], "tau_down": best[1], "f1": best[2], "grid": pd.DataFrame(rows)}


def choose_level_cut(pm25, y_alert, grid: Sequence[float] = LEVEL_RULE_GRID) -> dict[str, Any]:
    pm = np.asarray(pm25, dtype=float)
    y = np.asarray(y_alert, dtype=int)
    rows = []
    best_key = None
    best = None
    for c in grid:
        pred = (pm >= c).astype(int)
        tp = int(np.sum((pred == 1) & (y == 1)))
        fp = int(np.sum((pred == 1) & (y == 0)))
        fn = int(np.sum((pred == 0) & (y == 1)))
        f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.0
        rows.append({"cut": float(c), "f1": float(f1), "tp": tp, "fp": fp, "fn": fn})
        key = (round(f1, 6), -abs(float(c) - FLIP_THRESHOLD))
        if best_key is None or key > best_key:
            best_key = key
            best = (float(c), float(f1))
    return {"cut": best[0], "f1": best[1], "grid": pd.DataFrame(rows)}


def choose_family(val_f1: Mapping[str, float], order: Sequence[str] = FAMILIES) -> str:
    """FAMILY_RULE: highest validation F1, ties in FAMILIES order."""
    ranked = sorted(
        (fam for fam in order if fam in val_f1),
        key=lambda fam: (-round(float(val_f1[fam]), 6), list(order).index(fam)),
    )
    if not ranked:
        raise ValueError("no family scored")
    return ranked[0]


def choose_variant(
    candidates: Sequence[Mapping[str, Any]],
    old_val_f1: float,
    margin: float = F1_NON_INFERIORITY,
    order: Sequence[str] = VARIANTS,
) -> Mapping[str, Any]:
    """VARIANT_RULE. Each candidate has variant, w (None for P1), val_f1, val_switch_accuracy."""
    eligible = [c for c in candidates if float(c["val_f1"]) >= float(old_val_f1) - margin]
    if not eligible:
        raise ValueError("no variant meets the validation F1 condition")
    order = list(order)

    def key(c):
        return (
            -round(float(c["val_switch_accuracy"]), 6),
            -round(float(c["val_f1"]), 6),
            order.index(c["variant"]) if c["variant"] in order else len(order),
            float(c["w"]) if c.get("w") is not None else 0.0,
        )

    return sorted(eligible, key=key)[0]


def verdict(delta_f1_ci: Sequence[float], delta_switch_ci: Sequence[float], margin: float = F1_NON_INFERIORITY) -> str:
    """Apply VERDICT_RULE to two (low, high) 95% intervals of new − old."""
    f_lo, f_hi = float(delta_f1_ci[0]), float(delta_f1_ci[1])
    s_lo, s_hi = float(delta_switch_ci[0]), float(delta_switch_ci[1])
    if f_hi < -margin or s_hi < 0:
        return "WORSE"
    if f_lo > 0 and s_lo > 0:
        return "BETTER_BOTH"
    if s_lo > 0 and f_lo >= -margin:
        return "BETTER_ON_SWITCH_HOURS"
    return "NO_CLEAR_GAIN"


# --------------------------------------------------------------------------
# Scores
# --------------------------------------------------------------------------
def switch_breakdown(state, y_alert, pred) -> dict[str, Any]:
    """Accuracy on switch hours (up / down / all) and on hours that stay."""
    s = np.asarray(state, dtype=int)
    y = np.asarray(y_alert, dtype=int)
    yp = np.asarray(pred, dtype=int)
    sw = y != s
    ok = yp == y
    out: dict[str, Any] = {}
    for name, mask in (
        ("switch_all", sw),
        ("switch_up", sw & (s == 0)),
        ("switch_down", sw & (s == 1)),
        ("stay", ~sw),
    ):
        n = int(mask.sum())
        hit = int(ok[mask].sum())
        out[f"{name}_n"] = n
        out[f"{name}_correct"] = hit
        out[f"{name}_accuracy"] = float(hit / n) if n else float("nan")
    # Switch calls that did not happen.
    false_up = (s == 0) & (yp == 1) & (y == 0)
    false_down = (s == 1) & (yp == 0) & (y == 1)
    out["false_up_flips"] = int(false_up.sum())
    out["false_down_flips"] = int(false_down.sum())
    called = yp != s
    out["switch_calls"] = int(called.sum())
    tp = int((called & sw).sum())
    denom = int(called.sum()) + int(sw.sum())
    out["switch_f1"] = float(2 * tp / denom) if denom else float("nan")
    return out


def switch_f1(state, y_alert, pred) -> float:
    return switch_breakdown(state, y_alert, pred)["switch_f1"]


# --------------------------------------------------------------------------
# Bundle (interface used by the H1 quality monitor)
# --------------------------------------------------------------------------
def build_bundle(
    *,
    family: str,
    up_model,
    down_model,
    tau_up: float,
    tau_down: float,
    feature_cols: Sequence[str] = FLIP_FEATURE_COLS,
    variant: str = "p1_nozone",
    zone: Sequence[float] | None = None,
    switch_weight: float | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """``zone`` = (L, U) or None. Outside the zone predict_flip keeps s_t."""
    bundle = {
        "model_version": MODEL_VERSION,
        "family": family,
        "variant": variant,
        "zone": None if zone is None else [float(zone[0]), float(zone[1])],
        "switch_weight": None if switch_weight is None else float(switch_weight),
        "up": up_model,
        "down": down_model,
        "tau_up": float(tau_up),
        "tau_down": float(tau_down),
        "feature_cols": list(feature_cols),
        "flip_extra_features": list(FLIP_EXTRA_FEATURES),
        "alert_threshold": FLIP_THRESHOLD,
        "horizon_hours": FLIP_HORIZON_HOURS,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }
    if extra:
        bundle.update(dict(extra))
    return bundle


def save_flip_bundle(bundle: Mapping[str, Any], path: Path | str = DEFAULT_BUNDLE_PATH) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(dict(bundle), target, compress=3)
    return target


def load_flip_bundle(path: Path | str = DEFAULT_BUNDLE_PATH) -> dict:
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"{target} — run scripts/run_classification_flip.py")
    bundle = joblib.load(target)
    for key in ("up", "down", "tau_up", "tau_down", "feature_cols"):
        if key not in bundle:
            raise KeyError(f"flip bundle has no {key!r}")
    return bundle


def predict_flip(bundle: Mapping[str, Any], df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Return (pred 0/1, P(switch)) for every row of ``df``.

    ``df`` must already carry FLIP_EXTRA_FEATURES (see :func:`add_flip_features`).
    The state is read from ``pm25_ug_m3``. With a zone in the bundle, rows outside
    [L, U) get P(switch) = 0 and pred = s_t (persistence).
    """
    threshold = float(bundle.get("alert_threshold", FLIP_THRESHOLD))
    state = state_now(df["pm25_ug_m3"], threshold)
    x = flip_feature_frame(df, bundle["feature_cols"])
    x = x.reset_index(drop=True)
    active = in_zone(df["pm25_ug_m3"], bundle.get("zone"))
    p = switch_proba(bundle["up"], bundle["down"], x, state, active)
    pred = combine(state, p, bundle["tau_up"], bundle["tau_down"])
    return pred.astype(int), p.astype(float)


__all__ = [
    "ALERT_TARGET_COL",
    "FLIP_ZONE",
    "VARIANTS",
    "ComplementModel",
    "choose_variant",
    "choose_zone",
    "flip_feature_cols",
    "in_zone",
    "purge_to_split",
    "switch_weights",
    "zone_table",
    "FLIP_EXTRA_FEATURES",
    "FLIP_FEATURE_COLS",
    "MODEL_VERSION",
    "add_flip_features",
    "choose_family",
    "choose_level_cut",
    "choose_taus",
    "combine",
    "fit_side",
    "load_flip_bundle",
    "predict_flip",
    "save_flip_bundle",
    "state_now",
    "switch_breakdown",
    "switch_label",
    "switch_proba",
    "verdict",
]

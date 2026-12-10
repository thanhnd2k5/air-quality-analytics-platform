"""Feature groups and grouped importance for the alert models (plan v3, §4.3).

Single-feature importance splits credit among correlated columns (PM2.5(t)
and its lags carry nearly the same information), so the comparison is made
on six named groups. Every model input belongs to exactly one group.

Two measures are reported because groups still overlap:

* grouped permutation: shuffle all columns of a group together on validation
  and record the drop in a score. The model is not refit.
* drop-group refit: fit again without the group and record the drop. Another
  group can then take over the information (e.g. ``spatial_gradient`` = own
  PM2.5(t) − neighbour mean still carries the own level).
"""

from __future__ import annotations

from typing import Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from src.forecasting.constants import PM25_LAGS, PM25_ROLL_WINDOWS, POLLUTANT_COLS, POLLUTANT_LAGS, WEATHER_COLS
from src.forecasting.spatial_calendar import SPATIAL_FEATURES
from src.forecasting.upwind import UPWIND_FEATURES
from src.regional.constants import GROUP_NAME as REGIONAL_GROUP_NAME
from src.regional.constants import RINGS as REGIONAL_RINGS
from src.regional.features import regional_feature_columns

GROUP_LEVEL = "Mức bụi tại trạm"
GROUP_MOMENTUM = "Đà tăng giảm"
GROUP_SPATIAL = "Trạm lân cận + đầu gió"
GROUP_WEATHER = "Thời tiết"
GROUP_POLLUTANTS = "Chất ô nhiễm khác"
GROUP_CALENDAR = "Lịch"

GROUP_ORDER: tuple[str, ...] = (
    GROUP_LEVEL,
    GROUP_MOMENTUM,
    GROUP_SPATIAL,
    GROUP_WEATHER,
    GROUP_POLLUTANTS,
    GROUP_CALENDAR,
)
# H3a sentinel weather (plan §4.4 "Trạm gác ngoài Bắc Kinh (nếu có H3a)"). Kept out of
# GROUP_ORDER so models without it keep their six groups; ``group_columns`` adds it
# only when a sentinel column is among the inputs.
GROUP_SENTINEL = REGIONAL_GROUP_NAME
GROUP_ORDER_WITH_SENTINEL: tuple[str, ...] = (*GROUP_ORDER, GROUP_SENTINEL)

# ASCII keys for file names and CSV columns.
GROUP_SLUG = {
    GROUP_LEVEL: "level",
    GROUP_MOMENTUM: "momentum",
    GROUP_SPATIAL: "neighbours_upwind",
    GROUP_WEATHER: "weather",
    GROUP_POLLUTANTS: "other_pollutants",
    GROUP_CALENDAR: "calendar",
    GROUP_SENTINEL: "sentinel",
}


def _build_mapping() -> dict[str, str]:
    mapping: dict[str, str] = {}

    def put(cols, group):
        for c in cols:
            if c in mapping:
                raise ValueError(f"{c} is mapped twice")
            mapping[c] = group

    # Own PM2.5 level and its history. Station identity sits here too: the
    # cluster was built from each station's PM2.5 profile, and station_key is
    # the station's typical level. This can only enlarge the level group.
    put(
        (
            "pm25_ug_m3",
            *(f"pm25_lag_{k}" for k in PM25_LAGS),
            *(f"pm25_roll_mean_{w}" for w in PM25_ROLL_WINDOWS),
            "hours_into_episode",
            "in_episode_flag",
            "pm25_gap_to_threshold",
            "station_key",
            "cluster_id",
        ),
        GROUP_LEVEL,
    )
    put(("pm25_delta_1", "pm25_delta_3", "pm25_delta_6"), GROUP_MOMENTUM)
    put((*SPATIAL_FEATURES, *UPWIND_FEATURES), GROUP_SPATIAL)
    put(
        (
            *WEATHER_COLS,
            *(f"{c}_lag_1" for c in WEATHER_COLS),
            *(f"{c}_missing" for c in WEATHER_COLS),
        ),
        GROUP_WEATHER,
    )
    put(
        (
            *POLLUTANT_COLS,
            *(f"{c}_lag_{k}" for c in POLLUTANT_COLS for k in POLLUTANT_LAGS),
            *(f"{c}_missing" for c in POLLUTANT_COLS),
        ),
        GROUP_POLLUTANTS,
    )
    put(("hour", "month", "day_of_week", "season_code"), GROUP_CALENDAR)
    put(regional_feature_columns(REGIONAL_RINGS), GROUP_SENTINEL)
    return mapping


FEATURE_GROUPS: dict[str, str] = _build_mapping()


def group_columns(feature_cols: Sequence[str]) -> dict[str, list[str]]:
    """Group → columns of ``feature_cols`` in GROUP_ORDER. Unmapped columns raise.

    The sentinel group (H3a) is appended only when one of its columns is an input.
    """
    unknown = [c for c in feature_cols if c not in FEATURE_GROUPS]
    if unknown:
        raise KeyError(f"columns without an importance group: {unknown}")
    has_sentinel = any(FEATURE_GROUPS[c] == GROUP_SENTINEL for c in feature_cols)
    order = GROUP_ORDER_WITH_SENTINEL if has_sentinel else GROUP_ORDER
    out: dict[str, list[str]] = {g: [] for g in order}
    for c in feature_cols:
        out[FEATURE_GROUPS[c]].append(c)
    return out


def _permutation(n: int, rng: np.random.Generator, strata: np.ndarray | None) -> np.ndarray:
    if strata is None:
        return rng.permutation(n)
    perm = np.arange(n)
    for value in np.unique(strata):
        idx = np.flatnonzero(strata == value)
        perm[idx] = idx[rng.permutation(len(idx))]
    return perm


def permute_columns(x: pd.DataFrame, cols: Sequence[str], perm: np.ndarray) -> pd.DataFrame:
    """Copy of ``x`` where ``cols`` are shuffled together by the same row order."""
    out = x.copy()
    for c in cols:
        out[c] = x[c].to_numpy()[perm]
    return out


def grouped_permutation_importance(
    score_fn: Callable[[pd.DataFrame], float],
    x: pd.DataFrame,
    groups: Mapping[str, Sequence[str]],
    *,
    n_repeats: int = 5,
    seed: int = 42,
    strata: np.ndarray | None = None,
) -> pd.DataFrame:
    """Drop in ``score_fn`` when each group's columns are shuffled together.

    ``strata`` keeps each shuffle inside rows that share a value (used to keep
    the up/down routing of the flip model fixed). Empty groups get NaN.
    """
    x = x.reset_index(drop=True)
    baseline = float(score_fn(x))
    rows = []
    for g_idx, (group, cols) in enumerate(groups.items()):
        if not cols:
            rows.append({"group": group, "n_features": 0, "baseline": baseline, "score_mean": np.nan, "drop_mean": np.nan, "drop_std": np.nan})
            continue
        rng = np.random.default_rng([seed, g_idx])
        drops = []
        scores = []
        for _ in range(n_repeats):
            perm = _permutation(len(x), rng, strata)
            score = float(score_fn(permute_columns(x, cols, perm)))
            scores.append(score)
            drops.append(baseline - score)
        rows.append(
            {
                "group": group,
                "n_features": len(cols),
                "baseline": baseline,
                "score_mean": float(np.mean(scores)),
                "drop_mean": float(np.mean(drops)),
                "drop_std": float(np.std(drops, ddof=1)) if n_repeats > 1 else 0.0,
            }
        )
    return pd.DataFrame(rows)


def importance_shares(drops: Mapping[str, float] | pd.Series) -> pd.Series:
    """Share of the summed positive drops. Negative or missing drops count as 0."""
    s = pd.Series(drops, dtype=float).fillna(0.0).clip(lower=0.0)
    total = s.sum()
    if total <= 0:
        return s * 0.0
    return s / total

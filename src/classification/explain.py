"""Per-hour explanation of a multi-horizon alert by feature group (plan v3 §5).

Contribution of group g at row x:

    c_g(x) = p(x) − mean_k p(x with group g taken from background row b_k)

The K = 50 background rows are train rows of the same station and the same
season (of the origin hour). Positive c_g means the group's actual values push
the probability up compared with a typical hour of that station and season.

Station PM2.5 and the neighbour/upwind PM2.5 form ONE group, "Mức bụi hiện tại
(trạm + xung quanh)", so a swap never puts a clean station inside a polluted
neighbourhood or the reverse.

The two PM groups are swapped in log1p space so the history stays coherent:

* "Mức bụi hiện tại" takes the background's current level (station, IDW
  neighbours, upwind) and keeps this hour's shape: every lag / rolling mean
  is rescaled by the same factor as PM2.5(t).
* "Đà tăng giảm" keeps this hour's current level and takes the background's
  shape (lag / PM2.5(t) ratios over the last 24 h).

Where a ratio is undefined (missing neighbour or upwind value) the column is
copied from the background row. Derived columns (pm25_delta_1,
spatial_gradient, upwind_minus_local) are recomputed after every swap.

Station identity (station_key, cluster_id) is a sixth group that is never
swapped: the background comes from the same station, so its contribution is
0 by construction and it is not reported.

Contributions are not additive: they do not sum to p(x) − E[p].
"""

from __future__ import annotations

from typing import Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from src.classification.multi_horizon import LEVEL_NAMES_VI, N_LEVELS, RED_LEVEL

EXPLAIN_K = 50
EXPLAIN_SEED = 20160701
# Explanations are precomputed for test hours predicted Cam or Đỏ. If a horizon
# has more such hours than this, keep every predicted Đỏ hour and the Cam hours
# with the highest p(Cam or Đỏ) until the cap is reached.
MAX_EXPLAIN_ROWS_PER_HORIZON = 40_000
EXPLAIN_LEVELS = (2, 3)
# |contribution| below this many percentage points is reported as "almost no change".
NEGLIGIBLE_PP = 0.5

GROUP_PM_NOW = "pm_now"
GROUP_TREND = "trend"
GROUP_WEATHER = "weather"
GROUP_OTHER = "other_pollutants"
GROUP_CALENDAR = "calendar"
GROUP_STATION = "station_fixed"
# H3a: weather at the sentinel points outside Beijing (columns "rg_*"). Present only
# when the model was trained with the sentinel feature set.
GROUP_SENTINEL = "sentinel"

GROUP_ORDER = (GROUP_PM_NOW, GROUP_TREND, GROUP_WEATHER, GROUP_OTHER, GROUP_CALENDAR, GROUP_SENTINEL, GROUP_STATION)
EXPLAINED_GROUPS = (GROUP_PM_NOW, GROUP_TREND, GROUP_WEATHER, GROUP_OTHER, GROUP_CALENDAR)
EXPLAINED_GROUPS_SENTINEL = (*EXPLAINED_GROUPS, GROUP_SENTINEL)

GROUP_NAME_VI = {
    GROUP_PM_NOW: "Mức bụi hiện tại (trạm + xung quanh)",
    GROUP_TREND: "Đà tăng giảm",
    GROUP_WEATHER: "Thời tiết",
    GROUP_OTHER: "Chất ô nhiễm khác",
    GROUP_CALENDAR: "Lịch",
    GROUP_SENTINEL: "Trạm gác ngoài Bắc Kinh",
    GROUP_STATION: "Đặc điểm trạm (giữ cố định)",
}
# "Nếu <phrase> thì khả năng báo <target> giảm/tăng X điểm %."
GROUP_IF_VI = {
    GROUP_PM_NOW: "mức bụi hiện tại ở trạm và các trạm xung quanh như một giờ bình thường cùng mùa",
    GROUP_TREND: "đà tăng giảm của bụi trong 24 giờ qua như một giờ bình thường cùng mùa",
    GROUP_WEATHER: "gió, nhiệt độ và độ ẩm lúc đó như trung bình mùa",
    GROUP_OTHER: "PM10, CO và NO2 lúc đó như trung bình mùa",
    GROUP_CALENDAR: "giờ trong ngày và ngày trong tuần như một giờ bất kỳ cùng mùa",
    GROUP_SENTINEL: "thời tiết ở các trạm gác ngoài Bắc Kinh lúc đó như trung bình mùa",
}

# Column → group. Columns starting with "fut_" (perfect_prog weather) are weather.
_EXACT_GROUP: dict[str, str] = {
    "station_key": GROUP_STATION,
    "cluster_id": GROUP_STATION,
    "hour": GROUP_CALENDAR,
    "month": GROUP_CALENDAR,
    "day_of_week": GROUP_CALENDAR,
    "season_code": GROUP_CALENDAR,
    "pm25_ug_m3": GROUP_PM_NOW,
    "neighbor_pm25_mean": GROUP_PM_NOW,
    "spatial_gradient": GROUP_PM_NOW,
    "upwind_pm25": GROUP_PM_NOW,
    "upwind_minus_local": GROUP_PM_NOW,
    "upwind_unavailable": GROUP_PM_NOW,
    "upwind_weak_wind": GROUP_PM_NOW,
    "hours_into_episode": GROUP_PM_NOW,
    "in_episode_flag": GROUP_PM_NOW,
    "pm25_delta_1": GROUP_TREND,
    "neighbor_pm25_lag1": GROUP_TREND,
    "neighbor_pm25_lag3": GROUP_TREND,
    "upwind_pm25_lag1": GROUP_TREND,
    "wind_dir_sin": GROUP_WEATHER,
    "wind_dir_cos": GROUP_WEATHER,
}
_PREFIX_GROUP: tuple[tuple[str, str], ...] = (
    ("pm25_lag_", GROUP_TREND),
    ("pm25_roll_mean_", GROUP_TREND),
    ("temperature_c", GROUP_WEATHER),
    ("relative_humidity_pct", GROUP_WEATHER),
    ("wind_speed_m_s", GROUP_WEATHER),
    ("fut_", GROUP_WEATHER),
    ("pm10_ug_m3", GROUP_OTHER),
    ("co_ug_m3", GROUP_OTHER),
    ("no2_ug_m3", GROUP_OTHER),
    ("rg_", GROUP_SENTINEL),
)

# (anchor at t, history columns rescaled with it) — swapped in log1p space.
PM_FAMILIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "pm25_ug_m3",
        (
            "pm25_lag_1",
            "pm25_lag_2",
            "pm25_lag_3",
            "pm25_lag_6",
            "pm25_lag_12",
            "pm25_lag_24",
            "pm25_roll_mean_6",
            "pm25_roll_mean_24",
        ),
    ),
    ("neighbor_pm25_mean", ("neighbor_pm25_lag1", "neighbor_pm25_lag3")),
    ("upwind_pm25", ("upwind_pm25_lag1",)),
)
DERIVED_COLS = ("pm25_delta_1", "spatial_gradient", "upwind_minus_local")


def group_of(column: str) -> str:
    if column in _EXACT_GROUP:
        return _EXACT_GROUP[column]
    for prefix, group in _PREFIX_GROUP:
        if column.startswith(prefix):
            return group
    raise KeyError(f"No explanation group for feature {column!r}")


def feature_groups(feature_cols: Sequence[str]) -> dict[str, list[str]]:
    """Every feature in exactly one group (KeyError on an unknown column).

    The sentinel group appears only when the model has sentinel columns.
    """
    if len(set(feature_cols)) != len(feature_cols):
        raise ValueError("Duplicate feature columns")
    out: dict[str, list[str]] = {g: [] for g in GROUP_ORDER}
    for c in feature_cols:
        out[group_of(c)].append(c)
    if not out[GROUP_SENTINEL]:
        del out[GROUP_SENTINEL]
    return out


def explained_groups(groups: Mapping[str, Sequence[str]]) -> tuple[str, ...]:
    """Groups that get a contribution: EXPLAINED_GROUPS, plus the sentinel group when present."""
    return EXPLAINED_GROUPS_SENTINEL if groups.get(GROUP_SENTINEL) else EXPLAINED_GROUPS


# ---------------------------------------------------------------- sentinel points
_COMPASS_VI = ("bắc", "đông bắc", "đông", "đông nam", "nam", "tây nam", "tây", "tây bắc")


def sentinel_point_columns(feature_cols: Sequence[str]) -> dict[str, list[str]]:
    """Sentinel columns per point code. A ring's "north-west minus Beijing" and
    north-wind columns belong to that ring's north-west point."""
    from src.regional.constants import NW_POINT_BY_RING, SENTINEL_POINTS

    cols = [c for c in feature_cols if c.startswith("rg_")]
    out: dict[str, list[str]] = {}
    for p in SENTINEL_POINTS:
        mine = [c for c in cols if c.startswith(f"rg_{p.code}_")]
        for ring, code in NW_POINT_BY_RING.items():
            if code == p.code:
                mine += [c for c in cols if c.startswith(f"rg_{ring}_")]
        if mine:
            out[p.code] = mine
    covered = [c for v in out.values() for c in v]
    if sorted(covered) != sorted(cols):
        raise KeyError("sentinel columns without a point")
    return out


def wind_phrase_vi(speed_m_s: float, u: float, v: float) -> str:
    """"gió tây bắc 4 m/s" from speed and the u/v of the wind (direction it comes FROM)."""
    if not (np.isfinite(speed_m_s) and np.isfinite(u) and np.isfinite(v)):
        return ""
    if speed_m_s < 0.5:
        return "gần như lặng gió"
    deg = (np.degrees(np.arctan2(-u, -v)) + 360.0) % 360.0
    return f"gió {_COMPASS_VI[int(((deg + 22.5) % 360.0) // 45.0)]} {speed_m_s:.0f} m/s"


def sentinel_lead_vi(code: str, point_pp: float, x_row: Mapping[str, float]) -> str:
    """Clause naming the sentinel point whose own swap moves the target most."""
    from src.regional.constants import POINTS_BY_CODE

    name = POINTS_BY_CODE[code].name_vi
    wind = wind_phrase_vi(
        float(x_row.get(f"rg_{code}_wind_speed_10m", np.nan)),
        float(x_row.get(f"rg_{code}_wind_u", np.nan)),
        float(x_row.get(f"rg_{code}_wind_v", np.nan)),
    )
    state = f", lúc đó {wind}" if wind else ""
    return f"Rõ nhất ở {name}{state}: riêng điểm này góp {point_pp:+.1f} điểm %."


def sentinel_point_contributions(
    predict_proba: Callable[[pd.DataFrame], np.ndarray],
    x: pd.DataFrame,
    background: pd.DataFrame,
    point_cols: Mapping[str, Sequence[str]],
    target: np.ndarray,
    *,
    chunk_rows: int = 1000,
) -> pd.DataFrame:
    """Per sentinel point: 100 × (p_target(x) − mean_k p_target(x with that point from bg_k)).

    Same swap as the group contribution, one point at a time. ``target`` is
    "p_red" or "p_ge_cam" per row. Returns one column per point code.
    """
    groups = {code: list(cols) for code, cols in point_cols.items()}
    base, swapped = group_contributions(predict_proba, x, background, groups, explained=list(groups), chunk_rows=chunk_rows)
    tb = target_probs(base)
    on = {}
    for code, p in swapped.items():
        ts = target_probs(p)
        on[code] = 100.0 * np.where(np.asarray(target) == "p_red", tb["p_red"] - ts["p_red"], tb["p_ge_cam"] - ts["p_ge_cam"])
    return pd.DataFrame(on, index=x.index)


def _rescale(new_anchor: np.ndarray, col: np.ndarray, anchor: np.ndarray) -> np.ndarray:
    """expm1(log1p(new_anchor) + log1p(col) − log1p(anchor)), NaN where undefined."""
    with np.errstate(invalid="ignore"):
        v = np.expm1(np.log1p(new_anchor) + np.log1p(col) - np.log1p(anchor))
    return np.clip(v, 0.0, None)


def _recompute_derived(out: pd.DataFrame) -> None:
    cols = set(out.columns)
    if {"pm25_delta_1", "pm25_ug_m3", "pm25_lag_1"} <= cols:
        out["pm25_delta_1"] = out["pm25_ug_m3"].to_numpy(dtype=float) - out["pm25_lag_1"].to_numpy(dtype=float)
    if {"spatial_gradient", "pm25_ug_m3", "neighbor_pm25_mean"} <= cols:
        out["spatial_gradient"] = out["pm25_ug_m3"].to_numpy(dtype=float) - out["neighbor_pm25_mean"].to_numpy(dtype=float)
    if {"upwind_minus_local", "pm25_ug_m3", "upwind_pm25"} <= cols:
        out["upwind_minus_local"] = out["upwind_pm25"].to_numpy(dtype=float) - out["pm25_ug_m3"].to_numpy(dtype=float)


def swap_group(x: pd.DataFrame, bg: pd.DataFrame, group: str, groups: Mapping[str, Sequence[str]]) -> pd.DataFrame:
    """Row-aligned x and bg (same length, same columns). Return x with ``group`` from bg."""
    if len(x) != len(bg):
        raise ValueError("x and bg must be row-aligned")
    cols = list(groups.get(group, ()))
    out = x.copy()
    if not cols:
        return out
    bgv = bg.reset_index(drop=True)
    out = out.reset_index(drop=True)
    xv = x.reset_index(drop=True)
    if group == GROUP_PM_NOW:
        for c in cols:
            if c not in DERIVED_COLS:
                out[c] = bgv[c].to_numpy()
        for anchor, history in PM_FAMILIES:
            if anchor not in out.columns:
                continue
            new_anchor = bgv[anchor].to_numpy(dtype=float)
            for h in history:
                if h not in out.columns:
                    continue
                v = _rescale(new_anchor, xv[h].to_numpy(dtype=float), xv[anchor].to_numpy(dtype=float))
                out[h] = np.where(np.isfinite(v), v, bgv[h].to_numpy(dtype=float))
    elif group == GROUP_TREND:
        for c in cols:
            if c not in DERIVED_COLS:
                out[c] = bgv[c].to_numpy()
        for anchor, history in PM_FAMILIES:
            if anchor not in out.columns:
                continue
            own_anchor = xv[anchor].to_numpy(dtype=float)
            for h in history:
                if h not in out.columns:
                    continue
                v = _rescale(own_anchor, bgv[h].to_numpy(dtype=float), bgv[anchor].to_numpy(dtype=float))
                out[h] = np.where(np.isfinite(v), v, bgv[h].to_numpy(dtype=float))
    else:
        for c in cols:
            out[c] = bgv[c].to_numpy()
    _recompute_derived(out)
    return out


def sample_background(
    train: pd.DataFrame,
    station_key: int,
    season_code: int,
    *,
    k: int = EXPLAIN_K,
    seed: int = EXPLAIN_SEED,
    horizon: int = 0,
) -> pd.DataFrame:
    """K train rows of the same station and season (without replacement, fixed seed)."""
    pool = train[(train["station_key"] == station_key) & (train["season_code"] == season_code)]
    if pool.empty:
        raise ValueError(f"No background rows for station {station_key}, season {season_code}")
    rng = np.random.default_rng([int(seed), int(station_key), int(season_code), int(horizon)])
    take = rng.choice(len(pool), size=min(k, len(pool)), replace=False)
    return pool.iloc[np.sort(take)]


def target_probs(proba: np.ndarray) -> dict[str, np.ndarray]:
    """p_red = P(Đỏ); p_ge_cam = P(Cam) + P(Đỏ)."""
    return {"p_red": proba[:, RED_LEVEL], "p_ge_cam": proba[:, 2] + proba[:, RED_LEVEL]}


def group_contributions(
    predict_proba: Callable[[pd.DataFrame], np.ndarray],
    x: pd.DataFrame,
    background: pd.DataFrame,
    groups: Mapping[str, Sequence[str]],
    *,
    explained: Sequence[str] = EXPLAINED_GROUPS,
    chunk_rows: int = 1000,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """p(x) (n × N_LEVELS) and, per group, mean_k p(x with g from bg_k) (n × N_LEVELS).

    ``x`` and ``background`` hold the model's feature columns in model order.
    """
    feat = list(x.columns)
    bg = background.loc[:, feat].reset_index(drop=True)
    k = len(bg)
    base = predict_proba(x)
    swapped = {g: np.zeros((len(x), N_LEVELS)) for g in explained}
    for start in range(0, len(x), chunk_rows):
        part = x.iloc[start : start + chunk_rows].reset_index(drop=True)
        n = len(part)
        rep = part.loc[np.repeat(np.arange(n), k)].reset_index(drop=True)
        tiled = bg.loc[np.tile(np.arange(k), n)].reset_index(drop=True)
        for g in explained:
            if not groups.get(g):
                swapped[g][start : start + n] = predict_proba(part)
                continue
            p = predict_proba(swap_group(rep, tiled, g, groups))
            swapped[g][start : start + n] = p.reshape(n, k, N_LEVELS).mean(axis=1)
    return base, swapped


def sentence_vi(group: str, contribution_pp: float, target: str) -> str:
    """"Nếu gió … như trung bình mùa thì khả năng báo Đỏ giảm X điểm %"."""
    target_vi = "Đỏ" if target == "p_red" else "từ Cam trở lên"
    phrase = GROUP_IF_VI[group]
    if abs(contribution_pp) < NEGLIGIBLE_PP:
        return f"Nếu {phrase} thì khả năng báo {target_vi} gần như không đổi (dưới {NEGLIGIBLE_PP:g} điểm %)."
    verb = "giảm" if contribution_pp > 0 else "tăng"
    return f"Nếu {phrase} thì khả năng báo {target_vi} {verb} {abs(contribution_pp):.1f} điểm %."


def summary_vi(pred_level: int, horizon: int, p_red: float, p_ge_cam: float, top_group: str, top_pp: float) -> str:
    level = LEVEL_NAMES_VI[int(pred_level)]
    head = (
        f"Mô hình báo mức {level} cho {horizon} giờ tới "
        f"(khả năng Đỏ {100 * p_red:.0f}%, từ Cam trở lên {100 * p_ge_cam:.0f}%)."
    )
    if top_pp <= 0:
        return head + " Không nhóm yếu tố nào đẩy khả năng lên so với một giờ bình thường cùng mùa."
    name = GROUP_NAME_VI[top_group]
    # Lower-case the first letter only, so "Bắc Kinh" keeps its capitals.
    return head + f" Yếu tố đẩy lên nhiều nhất: {name[0].lower() + name[1:]} (+{top_pp:.1f} điểm %)."


def sentinel_leads(
    predict_proba: Callable[[pd.DataFrame], np.ndarray],
    x: pd.DataFrame,
    background: pd.DataFrame,
    groups: Mapping[str, Sequence[str]],
    base: np.ndarray,
    swapped: Mapping[str, np.ndarray],
    pred_level: np.ndarray,
) -> tuple[list[str], dict[str, int]]:
    """Lead clause per hour: only where the sentinel group is the top group (largest
    positive contribution on the sentence's target, ≥ NEGLIGIBLE_PP). The named point
    is the one whose own swap gives the largest positive contribution."""
    n = len(x)
    leads = [""] * n
    info = {"top_sentinel": 0, "named": 0}
    if GROUP_SENTINEL not in swapped or n == 0:
        return leads, info
    target = np.where(np.asarray(pred_level) == RED_LEVEL, "p_red", "p_ge_cam")
    tb = target_probs(base)
    names = list(swapped)
    on = np.column_stack(
        [
            100.0 * np.where(target == "p_red", tb["p_red"] - target_probs(swapped[g])["p_red"], tb["p_ge_cam"] - target_probs(swapped[g])["p_ge_cam"])
            for g in names
        ]
    )
    top = np.argmax(on, axis=1)
    j = names.index(GROUP_SENTINEL)
    rows = np.flatnonzero((top == j) & (on[:, j] >= NEGLIGIBLE_PP))
    info["top_sentinel"] = int(len(rows))
    if not len(rows):
        return leads, info
    point_cols = sentinel_point_columns(groups[GROUP_SENTINEL])
    xs = x.iloc[rows]
    per_point = sentinel_point_contributions(predict_proba, xs, background, point_cols, target[rows])
    best_code = per_point.idxmax(axis=1).to_numpy()
    best_pp = per_point.max(axis=1).to_numpy()
    for k, i in enumerate(rows):
        if best_pp[k] > 0:
            leads[i] = sentinel_lead_vi(str(best_code[k]), float(best_pp[k]), xs.iloc[k].to_dict())
            info["named"] += 1
    return leads, info


def explanation_rows(
    meta: pd.DataFrame,
    base: np.ndarray,
    swapped: Mapping[str, np.ndarray],
    *,
    horizon: int,
    model_version: str,
    pred_level: np.ndarray,
    sentinel_lead: Sequence[str] | None = None,
) -> pd.DataFrame:
    """Long table: one row per (hour, group), with the Vietnamese sentence.

    ``sentinel_lead`` (one string per hour, "" for none) is appended to the
    sentinel group's sentence and to the summary when that group is the top one.
    """
    tb = target_probs(base)
    n = len(meta)
    groups = list(swapped)
    target = np.where(np.asarray(pred_level) == RED_LEVEL, "p_red", "p_ge_cam")
    contrib = {}
    for g in groups:
        ts = target_probs(swapped[g])
        contrib[g] = {name: 100.0 * (tb[name] - ts[name]) for name in tb}
    # Contribution on the sentence's target probability.
    on_target = np.column_stack(
        [np.where(target == "p_red", contrib[g]["p_red"], contrib[g]["p_ge_cam"]) for g in groups]
    )
    order = np.argsort(-on_target, axis=1, kind="stable")
    rank = np.empty_like(order)
    rank[np.arange(n)[:, None], order] = np.arange(1, len(groups) + 1)[None, :]
    top_idx = order[:, 0]
    p_target = np.where(target == "p_red", tb["p_red"], tb["p_ge_cam"])
    lead = list(sentinel_lead) if sentinel_lead is not None else [""] * n
    summaries = []
    for i in range(n):
        s_i = summary_vi(pred_level[i], horizon, tb["p_red"][i], tb["p_ge_cam"][i], groups[top_idx[i]], on_target[i, top_idx[i]])
        if lead[i] and groups[top_idx[i]] == GROUP_SENTINEL and on_target[i, top_idx[i]] > 0:
            s_i += " " + lead[i]
        summaries.append(s_i)

    def _sentence(g: str, i: int, pp: float) -> str:
        text = sentence_vi(g, pp, target[i])
        if g == GROUP_SENTINEL and lead[i]:
            text += " " + lead[i]
        return text

    frames = []
    for j, g in enumerate(groups):
        frames.append(
            pd.DataFrame(
                {
                    "station_key": meta["station_key"].to_numpy(),
                    "station_name": meta["station_name"].to_numpy(),
                    "event_time_local": meta["event_time_local"].to_numpy(),
                    "target_time_local": meta["target_time_local"].to_numpy(),
                    "horizon_h": horizon,
                    "model_version": model_version,
                    "pred_level": np.asarray(pred_level, dtype=int),
                    "pred_level_vi": [LEVEL_NAMES_VI[int(v)] for v in pred_level],
                    "p_red": tb["p_red"],
                    "p_ge_cam": tb["p_ge_cam"],
                    "target": target,
                    "p_target": p_target,
                    "group_code": g,
                    "group_vi": GROUP_NAME_VI[g],
                    "rank": rank[:, j],
                    "contribution_pp": on_target[:, j],
                    "p_target_if_typical": p_target - on_target[:, j] / 100.0,
                    "contribution_red_pp": contrib[g]["p_red"],
                    "contribution_ge_cam_pp": contrib[g]["p_ge_cam"],
                    "sentence_vi": [_sentence(g, i, on_target[i, j]) for i in range(n)],
                    "summary_vi": summaries,
                }
            )
        )
    out = pd.concat(frames, ignore_index=True)
    return out.sort_values(["horizon_h", "station_key", "event_time_local", "rank"]).reset_index(drop=True)


def select_rows_to_explain(pred_level: np.ndarray, p_ge_cam: np.ndarray, cap: int = MAX_EXPLAIN_ROWS_PER_HORIZON) -> np.ndarray:
    """Indices of hours predicted Cam or Đỏ, capped by the documented rule."""
    pl = np.asarray(pred_level, dtype=int)
    red = np.flatnonzero(pl == RED_LEVEL)
    cam = np.flatnonzero(pl == 2)
    if len(red) + len(cam) <= cap:
        return np.sort(np.concatenate([red, cam]))
    room = max(cap - len(red), 0)
    cam_sorted = cam[np.argsort(-np.asarray(p_ge_cam)[cam], kind="stable")][:room]
    return np.sort(np.concatenate([red[:cap], cam_sorted]))

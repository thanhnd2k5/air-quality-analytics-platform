"""Round 2: the H3a sentinel group inside H2 (flip) and H3b (episode end).

The join must read sentinel and Beijing hours ≤ t only, for the exact helpers the
two pipelines call. Synthetic frames only: no network, no database.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import src.classification.episode_end as ee
from src.classification.flip import (
    FLIP_FEATURE_COLS,
    SENTINEL_FEATURES,
    SENTINEL_NORTH_WIND_THRESHOLD_M_S,
    add_sentinel_features,
    flip_feature_cols,
    sentinel_adopt_decision,
)
from src.classification.importance import (
    FEATURE_GROUPS,
    GROUP_ORDER,
    GROUP_ORDER_WITH_SENTINEL,
    GROUP_SENTINEL,
    group_columns,
)
from src.regional.constants import (
    CHOSEN_NORTH_WIND_THRESHOLD_M_S,
    CHOSEN_RINGS,
    GROUP_NAME,
    SENTINEL_POINTS,
)
from src.regional.features import BJ_PRESSURE, BJ_TEMPERATURE, regional_feature_columns

HOURS = pd.date_range("2016-01-01 00:00", periods=96, freq="h")
CUT = pd.Timestamp("2016-01-02 12:00")


def _regional(seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    parts = []
    for i, p in enumerate(SENTINEL_POINTS):
        n = len(HOURS)
        parts.append(
            pd.DataFrame(
                {
                    "point_code": p.code,
                    "event_time_local": HOURS,
                    "pressure_msl": 1020 + i + np.arange(n) * 0.1,
                    "temperature_2m": rng.normal(0, 5, n),
                    "dew_point_2m": rng.normal(-10, 5, n),
                    "relative_humidity_2m": rng.uniform(10, 90, n),
                    "wind_speed_10m": rng.uniform(0, 10, n),
                    "wind_direction_10m": rng.uniform(0, 360, n),
                    "precipitation": rng.uniform(0, 1, n),
                    "boundary_layer_height": rng.uniform(100, 2000, n),
                }
            )
        )
    return pd.concat(parts, ignore_index=True)


def _beijing() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "event_time_local": HOURS,
            BJ_PRESSURE: 1015.0 + np.arange(len(HOURS)) * 0.05,
            BJ_TEMPERATURE: np.linspace(-5, 5, len(HOURS)),
        }
    )


def _rows() -> pd.DataFrame:
    """Station-hours at origin t with a label hour t+1 (H2) / remaining time (H3b), shuffled."""
    times = HOURS[24:80]
    df = pd.DataFrame(
        {
            "station_key": np.repeat([1, 2], len(times)),
            "event_time_local": np.tile(times, 2),
            "target_time_local": np.tile(times + pd.Timedelta(hours=1), 2),
            "pm25_ug_m3": np.linspace(50, 200, 2 * len(times)),
            "remaining_h": np.tile(np.arange(len(times)) % 7 + 1, 2),
        }
    )
    return df.sample(frac=1.0, random_state=5).reset_index(drop=True)


def _future_edited(reg: pd.DataFrame, bj: pd.DataFrame, after: pd.Timestamp, inclusive: bool = False):
    reg2, bj2 = reg.copy(), bj.copy()
    later = reg2["event_time_local"] >= after if inclusive else reg2["event_time_local"] > after
    num = reg2.columns.drop(["point_code", "event_time_local"])
    reg2.loc[later, num] = reg2.loc[later, num] * 7 + 1000
    bj_later = bj2["event_time_local"] >= after if inclusive else bj2["event_time_local"] > after
    bj2.loc[bj_later, [BJ_PRESSURE, BJ_TEMPERATURE]] = -999.0
    return reg2, bj2


# --------------------------------------------------------------------------
# H2 (flip)
# --------------------------------------------------------------------------
def test_flip_sentinel_set_is_both_rings_and_extends_the_base():
    assert CHOSEN_RINGS == ("near", "far")
    assert SENTINEL_FEATURES == regional_feature_columns(("near", "far"))
    assert len(SENTINEL_FEATURES) == 132
    assert flip_feature_cols("sentinel") == (*FLIP_FEATURE_COLS, *SENTINEL_FEATURES)
    assert flip_feature_cols("base") == FLIP_FEATURE_COLS
    assert SENTINEL_NORTH_WIND_THRESHOLD_M_S == CHOSEN_NORTH_WIND_THRESHOLD_M_S == 2.0


def test_flip_sentinel_join_never_reads_after_t():
    reg, bj = _regional(), _beijing()
    base = add_sentinel_features(_rows(), reg, bj)
    reg2, bj2 = _future_edited(reg, bj, CUT)
    moved = add_sentinel_features(_rows(), reg2, bj2)
    upto = base["event_time_local"] <= CUT
    cols = list(SENTINEL_FEATURES)
    pd.testing.assert_frame_equal(base.loc[upto, cols], moved.loc[upto, cols])
    # Not vacuous: the edit shows after the cut.
    assert not np.allclose(base.loc[~upto, "rg_zjk_pressure_msl"], moved.loc[~upto, "rg_zjk_pressure_msl"])


def test_flip_sentinel_join_ignores_the_label_hour():
    """Editing the hour t+1 (the label hour) leaves the features of origin t alone."""
    reg, bj = _regional(), _beijing()
    rows = _rows()
    t = pd.Timestamp("2016-01-02 06:00")
    base = add_sentinel_features(rows, reg, bj)
    reg2, bj2 = _future_edited(reg, bj, t + pd.Timedelta(hours=1), inclusive=True)
    moved = add_sentinel_features(rows, reg2, bj2)
    at_t = base["event_time_local"] == t
    assert at_t.any()
    pd.testing.assert_frame_equal(base.loc[at_t, list(SENTINEL_FEATURES)], moved.loc[at_t, list(SENTINEL_FEATURES)])
    # Editing t itself does change them.
    reg3, bj3 = _future_edited(reg, bj, t, inclusive=True)
    moved3 = add_sentinel_features(rows, reg3, bj3)
    assert not np.allclose(base.loc[at_t, "rg_zjk_pressure_msl"], moved3.loc[at_t, "rg_zjk_pressure_msl"])


def test_flip_sentinel_join_keeps_rows_and_uses_the_chosen_threshold():
    reg, bj = _regional(), _beijing()
    rows = _rows()
    out = add_sentinel_features(rows, reg, bj)
    assert len(out) == len(rows)
    pd.testing.assert_frame_equal(out[rows.columns], rows)
    # Flag at the near NW point = north sector and speed ≥ 2.0 m/s, read at t.
    zjk = reg[reg["point_code"] == "zjk"].set_index("event_time_local")
    t = out["event_time_local"]
    spd = zjk.loc[t, "wind_speed_10m"].to_numpy()
    d = zjk.loc[t, "wind_direction_10m"].to_numpy() % 360
    expect = (((d >= 270) | (d <= 30)) & (spd >= 2.0)).astype(float)
    np.testing.assert_array_equal(out["rg_near_nw_north_wind_strong"].to_numpy(), expect)


def test_sentinel_columns_have_their_own_importance_group():
    assert all(FEATURE_GROUPS[c] == GROUP_SENTINEL for c in SENTINEL_FEATURES)
    assert GROUP_SENTINEL == GROUP_NAME == "Trạm gác ngoài Bắc Kinh"
    with_s = group_columns(list(flip_feature_cols("sentinel")))
    assert tuple(with_s) == GROUP_ORDER_WITH_SENTINEL
    assert with_s[GROUP_SENTINEL] == list(SENTINEL_FEATURES)
    assert tuple(group_columns(list(FLIP_FEATURE_COLS))) == GROUP_ORDER


def test_flip_adopt_rule():
    ok = dict(sentinel_val_f1=0.90, base_switch_accuracy=0.30, sentinel_switch_accuracy=0.32,
              delta_switch_ci=[0.001, 0.04], old_val_f1=0.8976)
    assert sentinel_adopt_decision(**ok)["decision"] == "ADOPT_SENTINEL"
    assert sentinel_adopt_decision(**{**ok, "delta_switch_ci": [-0.001, 0.04]})["decision"] == "KEEP_BASE"
    assert sentinel_adopt_decision(**{**ok, "sentinel_val_f1": 0.8920})["decision"] == "KEEP_BASE"
    assert sentinel_adopt_decision(**{**ok, "sentinel_switch_accuracy": 0.30})["decision"] == "KEEP_BASE"


# --------------------------------------------------------------------------
# H3b (episode end)
# --------------------------------------------------------------------------
def test_episode_end_sentinel_is_the_two_nw_points_of_both_rings():
    cols = ee.SENTINEL_FEATURE_COLS
    assert len(cols) == 42  # 18 per point × (zjk, eh) + 3 per ring × 2
    points = {c.split("_")[1] for c in cols if c.startswith("rg_") and not c.startswith(("rg_near_", "rg_far_"))}
    assert points == {"zjk", "eh"}
    assert {c for c in cols if c.startswith(("rg_near_", "rg_far_"))} == {
        f"rg_{r}_nw_{v}" for r in ("near", "far") for v in ("pressure_minus_bj", "temperature_minus_bj", "north_wind_strong")
    }
    assert ee.feature_cols_for("base") == ee.FEATURE_COLS
    assert ee.feature_cols_for("sentinel") == (*ee.FEATURE_COLS, *cols)
    assert ee.GROUP_SENTINEL in ee.GROUP_NAME_VI and ee.GROUP_SENTINEL in ee.GROUP_REASON_VI
    assert ee.GROUP_SENTINEL not in ee.FEATURE_GROUPS  # the deployed model's groups are unchanged


def test_episode_end_sentinel_join_never_reads_after_t():
    reg, bj = _regional(), _beijing()
    base = ee.add_sentinel_nw_features(_rows(), reg, bj)
    assert [c for c in base.columns if c.startswith("rg_")] == list(ee.SENTINEL_FEATURE_COLS)
    reg2, bj2 = _future_edited(reg, bj, CUT)
    moved = ee.add_sentinel_nw_features(_rows(), reg2, bj2)
    upto = base["event_time_local"] <= CUT
    cols = list(ee.SENTINEL_FEATURE_COLS)
    pd.testing.assert_frame_equal(base.loc[upto, cols], moved.loc[upto, cols])
    assert not np.allclose(base.loc[~upto, "rg_eh_pressure_msl"], moved.loc[~upto, "rg_eh_pressure_msl"])


def test_episode_end_sentinel_ignores_the_remaining_time():
    """The end hour (t + remaining_h) is never read: editing every hour after t changes nothing at t."""
    reg, bj = _regional(), _beijing()
    rows = _rows()
    out = ee.add_sentinel_nw_features(rows, reg, bj)
    for t in pd.to_datetime(rows["event_time_local"]).drop_duplicates().sort_values().iloc[::11]:
        reg2, bj2 = _future_edited(reg, bj, t)
        moved = ee.add_sentinel_nw_features(rows, reg2, bj2)
        at = out["event_time_local"] == t
        pd.testing.assert_frame_equal(out.loc[at, list(ee.SENTINEL_FEATURE_COLS)],
                                      moved.loc[at, list(ee.SENTINEL_FEATURE_COLS)])


def test_episode_end_adopt_rule():
    assert ee.sentinel_adopt_decision([-0.004, -0.0001])["decision"] == "ADOPT_SENTINEL"
    assert ee.sentinel_adopt_decision([-0.004, 0.0])["decision"] == "KEEP_BASE"
    assert ee.sentinel_adopt_decision([0.001, 0.003])["decision"] == "KEEP_BASE"


def test_episode_end_unknown_feature_set_raises():
    with pytest.raises(ValueError):
        ee.feature_cols_for("other")

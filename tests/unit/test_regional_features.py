"""H3a sentinel features: no look-ahead, u/v, north-wind flag, join, missing hours.

Synthetic frames only: no network, no database.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.regional.constants import GROUP_NAME, SENTINEL_POINTS
from src.regional.features import (
    BJ_PRESSURE,
    BJ_TEMPERATURE,
    add_regional_features,
    build_regional_panel,
    north_wind_flag,
    regional_feature_columns,
    wind_uv,
)

HOURS = pd.date_range("2016-01-01 00:00", periods=72, freq="h")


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


def _matrix() -> pd.DataFrame:
    # Two stations, origins from hour 12 on, shuffled to check row alignment.
    times = HOURS[12:60]
    df = pd.DataFrame(
        {
            "station_key": np.repeat([1, 2], len(times)),
            "event_time_local": np.tile(times, 2),
            "pm25_ug_m3": np.arange(2 * len(times), dtype=float),
        }
    )
    return df.sample(frac=1.0, random_state=3).reset_index(drop=True)


def test_features_at_t_unchanged_when_future_is_modified():
    reg = _regional()
    bj = _beijing()
    cut = pd.Timestamp("2016-01-02 06:00")
    base, group = add_regional_features(_matrix(), reg, beijing=bj)

    reg2 = reg.copy()
    later = reg2["event_time_local"] > cut
    num = reg2.columns.drop(["point_code", "event_time_local"])
    reg2.loc[later, num] = reg2.loc[later, num] * 7 + 1000
    bj2 = bj.copy()
    bj2.loc[bj2["event_time_local"] > cut, [BJ_PRESSURE, BJ_TEMPERATURE]] = -999.0
    moved, _ = add_regional_features(_matrix(), reg2, beijing=bj2)

    upto = base["event_time_local"] <= cut
    pd.testing.assert_frame_equal(
        base.loc[upto, list(group.columns)], moved.loc[upto, list(group.columns)]
    )
    # And the edit is visible after the cut (the test is not vacuous).
    after = ~upto
    assert not np.allclose(
        base.loc[after, "rg_zjk_pressure_msl"], moved.loc[after, "rg_zjk_pressure_msl"]
    )


def test_wind_uv_convention():
    u, v = wind_uv([10, 10, 10, 10], [0, 90, 180, 270])
    # From north → blows south (v<0); from east → blows west (u<0).
    np.testing.assert_allclose(u, [0, -10, 0, 10], atol=1e-9)
    np.testing.assert_allclose(v, [-10, 0, 10, 0], atol=1e-9)


def test_north_wind_flag_sector_threshold_and_missing():
    dirs = [0, 30, 31, 269, 270, 315, 360, 180, 315, np.nan, 315]
    spds = [6, 6, 6, 6, 6, 6, 6, 6, 4.9, 6, np.nan]
    flag = north_wind_flag(spds, dirs, 5.0)
    expected = [1, 1, 0, 0, 1, 1, 1, 0, 0, np.nan, np.nan]
    np.testing.assert_array_equal(flag, np.array(expected, dtype=float))


def test_join_alignment_and_values():
    reg = _regional()
    bj = _beijing()
    df = _matrix()
    out, group = add_regional_features(df, reg, beijing=bj)
    assert group.name == GROUP_NAME
    assert list(out.columns[: df.shape[1]]) == list(df.columns)
    assert len(out) == len(df)
    pd.testing.assert_frame_equal(out[df.columns], df)

    row = out.iloc[5]
    t = row["event_time_local"]
    zjk = reg[(reg.point_code == "zjk")].set_index("event_time_local")
    assert row["rg_zjk_pressure_msl"] == pytest.approx(zjk.loc[t, "pressure_msl"])
    assert row["rg_zjk_temperature_2m_chg_3h"] == pytest.approx(
        zjk.loc[t, "temperature_2m"] - zjk.loc[t - pd.Timedelta(hours=3), "temperature_2m"]
    )
    bjr = bj.set_index("event_time_local")
    assert row["rg_near_nw_pressure_minus_bj"] == pytest.approx(
        zjk.loc[t, "pressure_msl"] - bjr.loc[t, BJ_PRESSURE]
    )
    eh = reg[(reg.point_code == "eh")].set_index("event_time_local")
    assert row["rg_far_nw_temperature_minus_bj"] == pytest.approx(
        eh.loc[t, "temperature_2m"] - bjr.loc[t, BJ_TEMPERATURE]
    )
    u, v = wind_uv(zjk.loc[t, "wind_speed_10m"], zjk.loc[t, "wind_direction_10m"])
    assert row["rg_zjk_wind_u"] == pytest.approx(float(u))
    assert row["rg_zjk_wind_v"] == pytest.approx(float(v))


def test_timezone_aware_input_converted_to_local():
    reg = _regional()
    df = _matrix()
    base, _ = add_regional_features(df, reg)
    reg_utc = reg.copy()
    reg_utc["event_time_local"] = (
        reg_utc["event_time_local"].dt.tz_localize("Asia/Shanghai").dt.tz_convert("UTC")
    )
    moved, _ = add_regional_features(df, reg_utc)
    cols = list(regional_feature_columns())
    pd.testing.assert_frame_equal(base[cols], moved[cols])


def test_missing_hour_stays_missing_and_breaks_changes():
    reg = _regional()
    gap = pd.Timestamp("2016-01-02 00:00")
    reg = reg[~((reg.point_code == "zjk") & (reg.event_time_local == gap))]
    panel = build_regional_panel(reg, _beijing()).set_index("event_time_local")
    assert np.isnan(panel.loc[gap, "rg_zjk_pressure_msl"])
    assert np.isnan(panel.loc[gap, "rg_near_nw_north_wind_strong"])
    assert np.isnan(panel.loc[gap, "rg_near_nw_pressure_minus_bj"])
    # Every change whose window ends on the gap, or starts on it, is NaN.
    for k in (3, 6, 12):
        assert np.isnan(panel.loc[gap, f"rg_zjk_pressure_msl_chg_{k}h"])
        assert np.isnan(panel.loc[gap + pd.Timedelta(hours=k), f"rg_zjk_pressure_msl_chg_{k}h"])
    # The hour after the gap is not back-filled into it, and is itself present.
    assert np.isfinite(panel.loc[gap + pd.Timedelta(hours=1), "rg_zjk_pressure_msl"])
    # Other points are untouched.
    assert np.isfinite(panel.loc[gap, "rg_bd_pressure_msl"])


def test_origin_hour_outside_regional_range_is_nan():
    reg = _regional()
    df = pd.DataFrame({"station_key": [1], "event_time_local": [HOURS[-1] + pd.Timedelta(hours=5)]})
    out, group = add_regional_features(df, reg)
    assert out[list(group.columns)].isna().all(axis=None)


def test_rings_select_columns():
    near = regional_feature_columns(("near",))
    far = regional_feature_columns(("far",))
    both = regional_feature_columns()
    assert set(near).isdisjoint(far)
    assert set(both) == set(near) | set(far)
    assert any(c.startswith("rg_zjk_") for c in near)
    assert any(c.startswith("rg_eh_") for c in far)
    _, group = add_regional_features(_matrix(), _regional(), rings=("near",))
    assert group.columns == near and group.rings == ("near",)
    with pytest.raises(ValueError):
        regional_feature_columns(("middle",))


def test_control_point_uses_same_columns_and_no_lookahead():
    from src.regional.features import add_control_point_features

    reg = _regional()
    ctrl = reg[reg.point_code == "zjk"].assign(point_code="bjc")
    reg = pd.concat([reg, ctrl], ignore_index=True)
    out, cols = add_control_point_features(_matrix(), reg, "bjc")
    assert all(c.startswith("rg_bjc_") for c in cols)
    np.testing.assert_allclose(
        out["rg_bjc_pressure_msl_chg_6h"],
        add_regional_features(_matrix(), reg)[0]["rg_zjk_pressure_msl_chg_6h"],
    )
    # The control is never inside the sentinel group.
    _, group = add_regional_features(_matrix(), reg)
    assert not any(c.startswith("rg_bjc_") for c in group.columns)

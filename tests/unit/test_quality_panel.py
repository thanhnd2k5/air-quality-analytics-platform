"""H1 panel helpers: PM2.5 feature recomputation and substitution."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.forecasting.features import (
    add_causal_episode_features,
    add_pm25_delta,
    add_pm25_lags_and_rolls,
)
from src.quality.panel import PM25_FEATURE_COLS, compare_pm25_features, recompute_pm25_features, substitute_flagged
from src.quality.synthetic import synthetic_panel


def _reference_features(panel: pd.DataFrame) -> pd.DataFrame:
    """The features.py path on the same complete hourly grid."""
    base = panel.rename(columns={"pm25": "pm25_ug_m3"}).sort_values(["station_key", "event_time_local"])
    base = base.reset_index(drop=True)
    out = add_pm25_lags_and_rolls(base)
    out = add_pm25_delta(out)
    out = add_causal_episode_features(out)
    return out


def test_recompute_matches_features_py_with_gaps_and_episodes():
    panel = synthetic_panel(hours=24 * 6)
    panel.loc[panel.sample(frac=0.05, random_state=1).index, "pm25"] = np.nan
    panel.loc[panel["event_time_local"].dt.hour.between(10, 15), "pm25"] += 150.0  # dirty runs
    ref = _reference_features(panel)
    rows = ref.dropna(subset=["pm25_ug_m3", "pm25_lag_24", "pm25_roll_mean_24"]).reset_index(drop=True)
    stale = rows.copy()
    for col in PM25_FEATURE_COLS:
        stale[col] = -1
    rec = recompute_pm25_features(stale, panel, grid_start=str(panel["event_time_local"].min()))
    diff = compare_pm25_features(rec, rows)
    assert diff["mismatch_beyond_atol"].sum() == 0, diff
    assert (rec["hours_into_episode"] > 0).any()
    # non-PM2.5 columns untouched, order kept
    assert rec["station_key"].tolist() == rows["station_key"].tolist()


def test_recompute_reads_substituted_column_when_present():
    panel = synthetic_panel(hours=48)
    rows = _reference_features(panel).iloc[[30, 40]].reset_index(drop=True)
    sub = panel.copy()
    sub["pm25_used"] = sub["pm25"] + 1000.0
    rec = recompute_pm25_features(rows, sub, grid_start=str(panel["event_time_local"].min()))
    assert np.allclose(rec["pm25_ug_m3"], rows["pm25_ug_m3"] + 1000.0)


def test_substitute_flagged_keeps_original_and_ignores_soft_flags():
    panel = synthetic_panel(hours=24)
    before = panel.copy()
    t1, t2 = pd.Timestamp("2016-01-01 05:00"), pd.Timestamp("2016-01-01 06:00")
    key = int(panel["station_key"].iloc[0])
    flags = pd.DataFrame(
        {
            "station_key": [key, key, key],
            "event_time_local": [t1, t2, t1],
            "mode": ["causal", "causal", "offline"],
            "detector": ["SPIKE_DROP", "PM25_GT_PM10", "STUCK"],
            "is_alarm": [True, False, True],
        }
    )
    virtual = panel[["station_key", "event_time_local"]].assign(virtual_pm25=999.0)
    out = substitute_flagged(panel, flags, virtual)
    pd.testing.assert_frame_equal(panel, before)  # input not modified
    hit = (out["station_key"] == key) & (out["event_time_local"] == t1)
    soft = (out["station_key"] == key) & (out["event_time_local"] == t2)
    assert out.loc[hit, "pm25_used"].iloc[0] == 999.0
    assert out.loc[soft, "pm25_used"].iloc[0] == out.loc[soft, "pm25_observed"].iloc[0]
    assert np.array_equal(out["pm25_observed"].to_numpy(), panel["pm25"].to_numpy(), equal_nan=True)
    assert int(out["pm25_substituted"].sum()) == 1

"""Guardian step B: severity levels (no DB, no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quality.severity import (
    CASE_HOUR,
    CASE_STATION,
    CRITICAL,
    NOTABLE,
    SEVERITY_PARQUET,
    WATCH,
    add_levels,
    alarm_hours,
    classify,
    max_level,
    others_range,
    severity_counts,
)


def test_classify_rule():
    p_raw = [0.40, 0.585, 0.10, 0.70, np.nan, 0.51]
    p_sub = [0.60, 0.979, 0.25, 0.55, 0.9, 0.49]
    assert list(classify(p_raw, p_sub)) == [CRITICAL, NOTABLE, WATCH, WATCH, WATCH, CRITICAL]


def test_classify_boundaries():
    # exactly 0.5 counts as an alert; |Δp| of 0.25 counts as notable either way
    assert classify([0.49], [0.5])[0] == CRITICAL
    assert classify([0.1], [0.35])[0] == NOTABLE
    assert classify([0.9], [0.65])[0] == NOTABLE


def test_max_level():
    assert max_level([WATCH, NOTABLE, WATCH]) == NOTABLE
    assert max_level([WATCH, CRITICAL, NOTABLE]) == CRITICAL
    assert max_level([]) == WATCH


def test_add_levels_columns():
    f = pd.DataFrame({"p_raw": [0.585, 0.3], "p_sub": [0.979, 0.7]})
    out = add_levels(f)
    assert list(out["severity"]) == [NOTABLE, CRITICAL]
    assert list(out["decision_flips"]) == [False, True]
    assert out["delta_p"].round(3).tolist() == [0.394, 0.4]


def _flags():
    t = pd.Timestamp("2016-12-20 15:00")
    return pd.DataFrame({
        "station_key": [12, 12, 12, 3],
        "station_name": ["W", "W", "W", "D"],
        "event_time_local": [t, t, t + pd.Timedelta(hours=1), t],
        "mode": ["causal", "causal", "offline", "causal"],
        "detector": ["DRIFT", "SPIKE_DROP", "SPIKE_DROP", "PM25_GT_PM10"],
        "is_alarm": [True, True, True, False],
        "observed_pm25": [3.0, 3.0, 170.0, 50.0],
        "virtual_pm25": [461.0, 461.0, 459.0, 40.0],
        "z": [-26.0, -26.0, -5.0, 0.1],
        "alarm_episode_id": ["12-causal-1", "12-causal-1", "12-offline-1", ""],
    })


def test_alarm_hours_one_row_per_station_hour_causal_only():
    h = alarm_hours(_flags())
    assert len(h) == 1
    assert h.iloc[0]["detectors"] == "SPIKE_DROP+DRIFT"  # ALARM_CODES order


def test_others_range_excludes_own_station():
    t = pd.Timestamp("2016-12-20 15:00")
    v = pd.DataFrame({"station_key": [1, 2, 3], "event_time_local": [t] * 3, "observed_pm25": [3.0, 320.0, 628.0]})
    hours = pd.DataFrame({"station_key": [1], "event_time_local": [t]})
    r = others_range(v, hours)
    assert r.iloc[0].tolist() == [320.0, 628.0]


def test_severity_counts_scopes():
    s = pd.DataFrame({
        "event_time_local": pd.to_datetime(["2015-01-01", "2016-01-01", "2016-02-01"]),
        "station_name": ["A", "A", "B"],
        "severity": [WATCH, CRITICAL, WATCH],
    })
    c = severity_counts(s)
    tot = c[c["scope"] == "all"].set_index("severity")["hours"].to_dict()
    assert tot == {CRITICAL: 1, WATCH: 2}
    assert set(c["scope"]) == {"all", "year", "station", "station_year"}


@pytest.mark.skipif(not SEVERITY_PARQUET.is_file(), reason="run scripts/run_guardian.py --stage severity first")
def test_case_20161220_is_0585_to_0979():
    sev = pd.read_parquet(SEVERITY_PARQUET)
    row = sev[(sev["station_name"] == CASE_STATION) & (pd.to_datetime(sev["event_time_local"]) == CASE_HOUR)]
    assert len(row) == 1
    r = row.iloc[0]
    assert round(float(r["p_raw"]), 3) == 0.585
    assert round(float(r["p_sub"]), 3) == 0.979
    assert float(r["observed_pm25"]) == 3.0
    assert round(float(r["pm25_used"])) == 461
    assert r["severity"] == NOTABLE  # 0.585 is already an alert, so the decision does not flip

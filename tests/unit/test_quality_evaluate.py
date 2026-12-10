"""Evaluation helpers of the quality monitor."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.quality.evaluate import affected_rows, alert_scores, episode_table, hourly_confusion
from src.quality.panel import PM25_FEATURE_COLS


def test_hourly_confusion_counts_observed_rows_only():
    truth = np.array([[True, False], [False, False], [True, True]])
    alarm = np.array([[True, True], [False, False], [False, True]])
    observed = np.array([[True, True], [True, False], [True, True]])
    rows = np.array([True, True, True])
    c = hourly_confusion(truth, alarm, observed, rows)
    assert c == {"tp": 2, "fn": 1, "fp": 1, "tn": 1}


def test_episode_table_detection_and_delay():
    episodes = pd.DataFrame(
        [
            {"replicate": 0, "fault_id": "a", "fault_type": "DROP", "station_key": 1, "col": 0,
             "start": pd.Timestamp("2016-07-01 02:00"), "start_idx": 2, "end_idx": 4, "n_hours": 3, "param": 3.0},
            {"replicate": 0, "fault_id": "b", "fault_type": "STUCK", "station_key": 2, "col": 1,
             "start": pd.Timestamp("2016-07-01 00:00"), "start_idx": 0, "end_idx": 1, "n_hours": 2, "param": 5.0},
        ]
    )
    shape = (6, 2)
    masks = {c: np.zeros(shape, dtype=bool) for c in ("SPIKE_DROP", "SPIKE_UP", "STUCK", "DRIFT")}
    masks["SPIKE_DROP"][3, 0] = True
    clean = np.zeros(shape, dtype=bool)
    clean[1, 1] = True
    pm = np.full(shape, 100.0)
    pc = pm.copy()
    pc[2:5, 0] = 3.0
    t = episode_table(episodes, masks, clean, pm, pc, mode="causal")
    a, b = t.iloc[0], t.iloc[1]
    assert a["detected"] and a["delay_hours"] == 1 and a["first_detectors"] == "SPIKE_DROP" and a["material"]
    assert not b["detected"] and b["chance_hit_clean"] and not b["material"]


def test_alert_scores_onsets_use_clean_reading():
    y = np.array([1, 1, 0, 1])
    pred = np.array([1, 0, 0, 1])
    pm_t = np.array([50.0, 60.0, 30.0, 200.0])
    s = alert_scores(y, pred, pm_t)
    assert s["onsets"] == 2 and s["onsets_detected"] == 1 and s["onsets_per_1000"] == 500.0


def test_alert_scores_switch_hours_use_clean_reading():
    # clean state at t: 0, 0, 1, 1, 0 (threshold 115); y: 1, 0, 0, 1, 0
    pm_t = np.array([50.0, 60.0, 130.0, 200.0, 10.0])
    y = np.array([1, 0, 0, 1, 0])
    pred = np.array([1, 1, 1, 1, 0])
    s = alert_scores(y, pred, pm_t)
    assert (s["switch_up_n"], s["switch_up_correct"], s["switch_up_accuracy"]) == (1, 1, 1.0)
    assert (s["switch_down_n"], s["switch_down_correct"], s["switch_down_accuracy"]) == (1, 0, 0.0)
    assert (s["switch_all_n"], s["switch_all_correct"]) == (2, 1)


def test_affected_rows_flags_any_pm25_feature_change():
    base = pd.DataFrame({c: [1.0, 2.0, np.nan] for c in PM25_FEATURE_COLS})
    other = base.copy()
    other.loc[1, "pm25_lag_6"] = 9.0
    assert affected_rows(other, base).tolist() == [False, True, False]

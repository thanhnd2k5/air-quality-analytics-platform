"""Advice per group + tomorrow's safe hours (src/advice)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.advice import constants as C
from src.advice.core import (
    bootstrap_scores,
    choose_cut,
    confusion,
    group_calls,
    hourly_observations,
    lookup,
    merge_windows,
    scores_from_counts,
    slot_max_level,
    slot_truth,
    unsafe_score,
    unsafe_truth,
    window_text,
)


# ---------------------------------------------------------------------------
# Fixed definitions
# ---------------------------------------------------------------------------
def test_groups_are_fixed_as_designed():
    g = C.GROUP_BY_KEY
    assert [x.key for x in C.GROUPS] == ["healthy", "children", "elderly", "asthma"]
    assert g["healthy"].unsafe_min_level == 3 and g["healthy"].rule == C.RULE_MAX_F1
    for k in ("children", "elderly", "asthma"):
        assert g[k].unsafe_min_level == 2 and g[k].rule == C.RULE_RECALL_FLOOR
    assert g["children"].recall_target == g["elderly"].recall_target == 0.90
    assert g["asthma"].recall_target == 0.95


def test_decision_hour_covers_tomorrow_exactly():
    origin = pd.Timestamp("2016-07-01") + pd.Timedelta(hours=C.DECISION_HOUR)
    starts = [origin + pd.Timedelta(hours=h) for h in C.HORIZONS]
    assert all(s.date() == pd.Timestamp("2016-07-02").date() for s in starts)
    assert [s.hour for s in starts] == list(range(0, 24, C.SLOT_HOURS))


def test_advice_text_per_group_and_level():
    for g in C.GROUPS:
        assert len(C.ADVICE_VI[g.key]) == 4
        assert all(t.strip() for t in C.ADVICE_VI[g.key])
    assert "không phải lời khuyên y tế" in C.DISCLAIMER_VI


@pytest.mark.parametrize(
    "pred, unsafe, band, expected",
    [(0, True, 2, 2), (3, True, 2, 3), (2, False, 2, 1), (0, False, 2, 0), (2, False, 3, 2), (3, False, 3, 2), (1, True, 3, 3)],
)
def test_advice_level_agrees_with_call(pred, unsafe, band, expected):
    assert C.advice_level(pred, unsafe, band) == expected


# ---------------------------------------------------------------------------
# Scores
# ---------------------------------------------------------------------------
def test_unsafe_score_sums_band_probabilities():
    f = pd.DataFrame({f"ps_level_{k}": [0.1, 0.2, 0.3, 0.4][k:k + 1] for k in range(4)})
    assert unsafe_score(f, 3, "smoothed")[0] == pytest.approx(0.4)
    assert unsafe_score(f, 2, "smoothed")[0] == pytest.approx(0.7)


def test_unsafe_truth_marks_unknown():
    assert unsafe_truth([0, 1, 2, 3, -1], 2).tolist() == [0, 0, 1, 1, -1]


def test_scores_from_counts():
    s = scores_from_counts(tp=8, fp=2, fn=2, tn=88)
    assert float(s["recall"]) == pytest.approx(0.8)
    assert float(s["precision"]) == pytest.approx(0.8)
    assert float(s["safe_reliability"]) == pytest.approx(88 / 90)
    assert float(s["safe_found"]) == pytest.approx(88 / 90)
    assert float(s["false_alarm_rate"]) == pytest.approx(2 / 90)
    assert float(s["share_truly_safe"]) == pytest.approx(0.9)


def test_group_calls_missing_score():
    assert group_calls([0.2, 0.5, np.nan], 0.5).tolist() == [0, 1, -1]


# ---------------------------------------------------------------------------
# Cut-off rules
# ---------------------------------------------------------------------------
def _toy():
    y = np.array([1] * 10 + [0] * 10)
    s = np.concatenate([np.linspace(0.95, 0.50, 10), np.linspace(0.45, 0.0, 10)])
    return y, s


def test_recall_floor_takes_largest_cut_meeting_target():
    y, s = _toy()
    c = choose_cut(y, s, C.RULE_RECALL_FLOOR, 0.9)
    # 9 of 10 unsafe rows have score >= 0.55; the 10th is 0.50.
    assert c["cut"] == pytest.approx(0.55)
    assert c["recall"] == pytest.approx(0.9)
    assert c["target_reached"] is True


def test_recall_floor_unreachable_falls_back_to_smallest_cut():
    y = np.array([1, 1, 0])
    s = np.array([0.0, 0.0, 0.5])
    c = choose_cut(y, s, C.RULE_RECALL_FLOOR, 0.95)
    assert c["cut"] == C.CUT_GRID[0]
    assert c["target_reached"] is False


def test_max_f1_ties_take_larger_cut():
    y, s = _toy()
    c = choose_cut(y, s, C.RULE_MAX_F1, None)
    # Perfect separation between 0.45 and 0.50: every cut in (0.45, 0.50] gives F1 = 1.
    assert c["f1"] == pytest.approx(1.0)
    assert c["cut"] == pytest.approx(0.50)


def test_choose_cut_ignores_unknown_truth():
    y = np.array([1, 0, -1])
    s = np.array([0.9, 0.1, 0.9])
    c = choose_cut(y, s, C.RULE_MAX_F1, None)
    assert c["n"] == 2


def test_choose_cut_pm_grid():
    y = np.array([1, 1, 0, 0])
    pm = np.array([120.0, 80.0, 40.0, 20.0])
    c = choose_cut(y, pm, C.RULE_RECALL_FLOOR, 0.9, grid=C.PM_CUT_GRID)
    assert c["cut"] == 80.0


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------
def test_bootstrap_point_matches_counts_and_ci_brackets():
    rng = np.random.default_rng(0)
    t = pd.date_range("2016-07-01", periods=24 * 60, freq="h")
    y = rng.integers(0, 2, len(t))
    a = np.where(rng.random(len(t)) < 0.8, y, 1 - y)
    b = np.zeros(len(t), dtype=int)
    res = bootstrap_scores(t, y, {"a": a, "b": b}, [("a", "b")], reps=200)
    c = confusion(y, a)
    assert res["methods"]["a"]["counts"] == c
    r = res["methods"]["a"]["recall"]
    assert r["point"] == pytest.approx(c["tp"] / (c["tp"] + c["fn"]))
    assert r["ci"][0] <= r["point"] <= r["ci"][1]
    assert res["n_blocks"] == 12  # 60 days / 5-day blocks
    d = res["pairs"]["a_minus_b"]["recall"]
    assert d["point"] == pytest.approx(r["point"] - 0.0)


def test_bootstrap_drops_rows_missing_in_any_method():
    t = pd.date_range("2016-07-01", periods=10, freq="D")
    y = np.array([1, 0] * 5)
    a = y.copy()
    b = y.copy()
    b[0] = -1
    y2 = y.copy()
    y2[1] = -1
    res = bootstrap_scores(t, y2, {"a": a, "b": b}, reps=10)
    assert res["n_rows"] == 8


# ---------------------------------------------------------------------------
# Observations, slots, windows
# ---------------------------------------------------------------------------
def _obs():
    f = pd.DataFrame(
        {
            "station_key": [1, 1, 1],
            "event_time_local": pd.to_datetime(["2016-07-01 21:00", "2016-07-01 22:00", "2016-07-01 23:00"]),
            "pm25_ug_m3": [10.0, 20.0, np.nan],
            "target_time_local": pd.to_datetime(["2016-07-02 00:00", "2016-07-02 01:00", "2016-07-02 02:00"]),
            "y_pm25_target": [30.0, 80.0, 50.0],
        }
    )
    return hourly_observations([f])


def test_hourly_observations_and_lookup():
    obs = _obs()
    v = lookup(obs, [1, 1, 2], pd.to_datetime(["2016-07-02 01:00", "2016-07-01 23:00", "2016-07-02 01:00"]))
    assert v[0] == 80.0 and np.isnan(v[1]) and np.isnan(v[2])


def test_slot_max_level_and_truth():
    obs = _obs()
    mx, n = slot_max_level(obs, np.array([1, 1]), pd.to_datetime(["2016-07-02 00:00", "2016-07-02 02:00"]).to_numpy())
    assert mx.tolist() == [2, 1]  # 80 → Cam; only 50 (Vàng) observed in the second slot
    assert n.tolist() == [3, 1]
    # sensitive band (≥ Cam): first slot unsafe; second has one observed hour < MIN → unknown
    assert slot_truth(mx, n, 2).tolist() == [1, -1]
    # healthy band (Đỏ): first slot safe
    assert slot_truth(mx, n, 3).tolist() == [0, -1]


def test_slot_truth_unsafe_with_one_hour_counts():
    assert slot_truth([3], [1], 3).tolist() == [1]


def test_merge_windows():
    starts = list(range(0, 24, 3))
    safe = [True, True, False, True, True, True, None, True]
    assert merge_windows(starts, safe) == [(0, 6), (9, 18), (21, 24)]
    assert window_text(merge_windows(starts, safe)) == "00:00–06:00, 09:00–18:00, 21:00–24:00"
    assert merge_windows(starts, [False] * 8) == []
    assert merge_windows(starts, [True] * 8) == [(0, 24)]

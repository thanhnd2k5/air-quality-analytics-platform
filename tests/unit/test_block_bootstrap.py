"""Day-block bootstrap: whole days move together, seeds repeat, paired deltas are exact at the point."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.classification.block_bootstrap import (
    block_sums,
    day_codes,
    f1_from_counts,
    paired_day_bootstrap,
    percentile_ci,
    resample_weights,
)


def test_day_codes_group_hours_of_one_calendar_day():
    times = pd.to_datetime(["2016-07-01 00:00", "2016-07-01 23:00", "2016-07-02 00:00", "2016-07-01 05:00"])
    codes, days = day_codes(times)
    assert codes.tolist() == [0, 0, 1, 0]
    assert len(days) == 2


def test_resample_weights_draw_n_blocks_per_resample_and_repeat_with_seed():
    a = resample_weights(30, n_resamples=50, seed=7)
    b = resample_weights(30, n_resamples=50, seed=7)
    c = resample_weights(30, n_resamples=50, seed=8)
    assert a.shape == (50, 30)
    assert (a.sum(axis=1) == 30).all()
    assert (a == b).all()
    assert not (a == c).all()


def test_block_sums_add_rows_inside_each_day():
    codes = np.array([0, 0, 1, 2, 2, 2])
    table = block_sums(codes, {"x": np.array([1, 2, 3, 4, 5, 6])}, 3)
    assert table["x"].tolist() == [3.0, 3.0, 15.0]


def test_f1_from_counts_matches_definition():
    assert f1_from_counts(8, 2, 2) == pytest.approx(0.8)
    assert np.isnan(f1_from_counts(0, 0, 0))


def test_percentile_ci_of_constant_is_that_constant():
    assert percentile_ci(np.full(100, 0.25)) == (0.25, 0.25)


def _toy(days: int = 20, hours: int = 24, seed: int = 0):
    rng = np.random.default_rng(seed)
    times = pd.date_range("2016-07-01", periods=days * hours, freq="h")
    state = rng.integers(0, 2, len(times))
    flip = rng.random(len(times)) < 0.1
    y = np.where(flip, 1 - state, state)
    return times, state, y


def test_identical_models_have_zero_delta_everywhere():
    times, state, y = _toy()
    out = paired_day_bootstrap(times, state, y, {"a": y.copy(), "b": y.copy()}, [("a", "b")], n_resamples=200, seed=1)
    for metric, entry in out["comparisons"]["a_minus_b"].items():
        assert entry["point"] == pytest.approx(0.0), metric
        assert entry["ci"] == pytest.approx([0.0, 0.0]), metric


def test_point_delta_equals_full_sample_difference_and_ci_brackets_it():
    times, state, y = _toy()
    perfect = y.copy()
    out = paired_day_bootstrap(times, state, y, {"perfect": perfect, "persist": state}, [("perfect", "persist")],
                               n_resamples=300, seed=2)
    cmp = out["comparisons"]["perfect_minus_persist"]
    # Persistence gets 0% of switch hours; a perfect model gets 100%.
    assert cmp["switch_accuracy"]["point"] == pytest.approx(1.0)
    assert out["models"]["persist"]["switch_accuracy"]["point"] == 0.0
    lo, hi = cmp["f1"]["ci"]
    assert lo <= cmp["f1"]["point"] <= hi
    assert out["n_blocks"] == 20
    assert out["n_resamples"] == 300


def test_bootstrap_repeats_with_the_same_seed():
    times, state, y = _toy(seed=3)
    noisy = np.where(np.random.default_rng(4).random(len(y)) < 0.2, 1 - y, y)
    a = paired_day_bootstrap(times, state, y, {"m": noisy, "p": state}, [("m", "p")], n_resamples=100, seed=5)
    b = paired_day_bootstrap(times, state, y, {"m": noisy, "p": state}, [("m", "p")], n_resamples=100, seed=5)
    assert a["comparisons"] == b["comparisons"]

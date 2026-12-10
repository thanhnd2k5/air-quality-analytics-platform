"""Acceptance (plan §3.8): the virtual station never reads the station it estimates."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quality.monitor import stations_frame
from src.quality.virtual_station import (
    design_matrix,
    fit_learned,
    mad_scale,
    neighbor_index,
    panel_arrays,
    predict_method,
)
from src.quality.synthetic import synthetic_panel


def _arrays(panel):
    return panel_arrays(panel)


@pytest.fixture(scope="module")
def setup():
    panel = synthetic_panel(hours=24 * 10, seed=3)
    arrays = _arrays(panel)
    neighbors = neighbor_index(arrays, stations_frame())
    train = np.zeros(len(arrays.times), dtype=bool)
    train[: 24 * 7] = True
    return panel, arrays, neighbors, train


def test_neighbors_exclude_self(setup):
    _, arrays, neighbors, _ = setup
    for j, (cols, weights) in neighbors.items():
        assert j not in cols
        assert len(cols) == 3
        assert np.isclose(weights.sum(), 1.0)


def test_design_matrix_ignores_own_pm25(setup):
    panel, arrays, _, _ = setup
    j = 4
    own_key = arrays.station_keys[j]
    other_key = arrays.station_keys[(j + 1) % 12]
    tampered = panel.copy()
    tampered.loc[tampered["station_key"] == own_key, "pm25"] = 7777.0
    x0 = design_matrix(arrays, j)
    x1 = design_matrix(_arrays(tampered), j)
    assert np.array_equal(x0, x1, equal_nan=True)
    moved = panel.copy()
    moved.loc[moved["station_key"] == other_key, "pm25"] *= 3.0
    assert not np.array_equal(x0, design_matrix(_arrays(moved), j), equal_nan=True)


@pytest.mark.parametrize("method", ["idw3", "median3", "histgb", "mlp"])
def test_virtual_unchanged_when_own_station_is_corrupted(setup, method, monkeypatch):
    panel, arrays, neighbors, train = setup
    if method == "histgb":
        monkeypatch.setitem(__import__("src.quality.constants", fromlist=["x"]).HISTGB_PARAMS, "max_iter", 20)
    if method == "mlp":
        monkeypatch.setitem(__import__("src.quality.constants", fromlist=["x"]).MLP_PARAMS, "max_iter", 5)
    models = fit_learned(method, arrays, train) if method in ("histgb", "mlp") else {}
    base = predict_method(method, arrays, neighbors, models)
    for j in (0, 7):
        key = arrays.station_keys[j]
        tampered = panel.copy()
        sel = tampered["station_key"] == key
        tampered.loc[sel, "pm25"] = np.where(np.arange(sel.sum()) % 2 == 0, 3.0, 2000.0)
        pred = predict_method(method, _arrays(tampered), neighbors, models)
        assert np.allclose(pred[:, j], base[:, j], equal_nan=True), method
        # at least one other station's estimate does read station j
        others_changed = ~np.isclose(pred, base, equal_nan=True)
        others_changed[:, j] = False
        assert others_changed.any(), method


def test_mad_scale_per_station_season(setup):
    _, arrays, _, train = setup
    resid = np.random.default_rng(0).normal(0, 0.3, arrays.pm.shape)
    scale = mad_scale(resid, arrays.times, train)
    winter = [scale[(j, "winter")] for j in range(12)]
    assert all(0.2 < s < 0.4 for s in winter)
    assert np.isnan(scale[(0, "summer")])


def test_season_map_matches_dim_date():
    from src.clustering.window_profiles import meteorological_season
    from src.quality.virtual_station import SEASON_OF_MONTH

    months = pd.Series(range(1, 13))
    assert meteorological_season(months).tolist() == [SEASON_OF_MONTH[m] for m in range(1, 13)]

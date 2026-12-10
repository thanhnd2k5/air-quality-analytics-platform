"""Acceptance (plan §3.8): injection is reproducible with the same seed."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quality import constants as C
from src.quality.inject import apply_faults, corrupted_panel, noise_scale_by_station, plan_faults
from src.quality.synthetic import synthetic_panel
from src.quality.virtual_station import panel_arrays


@pytest.fixture(scope="module")
def arrays():
    panel = synthetic_panel(hours=24 * 200, seed=2, start="2016-06-20 00:00:00")
    return panel, panel_arrays(panel)


def test_same_seed_same_faults(arrays):
    _, a = arrays
    e1 = plan_faults(a.times, a.station_keys, a.station_names, a.pm, replicate=3)
    e2 = plan_faults(a.times, a.station_keys, a.station_names, a.pm, replicate=3)
    pd.testing.assert_frame_equal(e1, e2)
    scale = noise_scale_by_station(a.pm, np.ones(len(a.times), dtype=bool))
    c1, t1 = apply_faults(a.pm, e1, scale)
    c2, t2 = apply_faults(a.pm, e2, scale)
    assert np.array_equal(c1, c2, equal_nan=True) and np.array_equal(t1, t2)
    e3 = plan_faults(a.times, a.station_keys, a.station_names, a.pm, replicate=4)
    assert not e1[["station_key", "start"]].equals(e3[["station_key", "start"]])


def test_fault_plan_shape(arrays):
    _, a = arrays
    eps = plan_faults(a.times, a.station_keys, a.station_names, a.pm, replicate=0)
    assert eps["fault_type"].value_counts().to_dict() == C.INJECT_COUNTS
    assert (eps["start"] >= pd.Timestamp(C.INJECT_START)).all()
    assert (eps["end"] <= pd.Timestamp(C.INJECT_END)).all()
    for ftype, (lo, hi) in C.INJECT_HOURS.items():
        n = eps.loc[eps["fault_type"] == ftype, "n_hours"]
        assert n.between(lo, hi).all()
    for _, g in eps.groupby("col"):
        g = g.sort_values("start_idx")
        assert (g["start_idx"].iloc[1:].to_numpy() - g["end_idx"].iloc[:-1].to_numpy() > C.INJECT_BUFFER_HOURS).all()


def test_apply_faults_values_and_truth(arrays):
    panel, a = arrays
    eps = plan_faults(a.times, a.station_keys, a.station_names, a.pm, replicate=1)
    original = a.pm.copy()
    corrupt, truth = apply_faults(a.pm, eps, np.full(12, 0.1))
    assert np.array_equal(a.pm, original, equal_nan=True)
    for ep in eps.itertuples():
        seg = slice(ep.start_idx, ep.end_idx + 1)
        if ep.fault_type == "DROP":
            assert (corrupt[seg, ep.col] == 3.0).all()
        if ep.fault_type == "STUCK":
            vals = corrupt[seg, ep.col]
            assert np.nanmax(vals) == np.nanmin(vals) == ep.param
        if ep.fault_type == "SPIKE":
            assert 3.0 <= ep.param <= 5.0
    outside = ~truth
    assert np.array_equal(corrupt[outside], a.pm[outside], equal_nan=True)
    hours = int(truth.sum())
    assert 0.004 * truth.size < hours  # ~1% of the injection window, well above zero
    long = corrupted_panel(panel, a.times, a.station_keys, corrupt)
    assert np.array_equal(long["pm25_clean"].to_numpy(), panel["pm25"].to_numpy(), equal_nan=True)

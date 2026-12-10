"""Detectors, and acceptance (plan §3.8): causal flags do not move when the future changes."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quality.detectors import (
    Thresholds,
    alarm_union,
    count_episodes,
    cusum_stats,
    drift_masks,
    episode_ids,
    flags_long,
    flat_run_start,
    pm25_gt_pm10_mask,
    spike_masks,
    stuck_masks,
)
from src.quality.monitor import detect, score_panel, stations_frame
from src.quality.synthetic import synthetic_panel
from src.quality.virtual_station import VirtualStation, neighbor_index, panel_arrays

TH = Thresholds(k_drop=4.0, k_up=4.0, stuck_hours=4, cusum_h=20.0, or_frozen_causal=True)


def _idw_station(panel: pd.DataFrame) -> VirtualStation:
    arrays = panel_arrays(panel)
    scale = {(j, s): 0.15 for j in range(12) for s in ("winter", "spring", "summer", "autumn")}
    return VirtualStation(
        method="idw3",
        station_keys=list(arrays.station_keys),
        station_names=list(arrays.station_names),
        neighbors=neighbor_index(arrays, stations_frame()),
        scale=scale,
    )


def _inject(panel: pd.DataFrame) -> pd.DataFrame:
    """A drop, a spike, a stuck run and a drift at different stations."""
    p = panel.copy()
    t = p["event_time_local"]
    keys = sorted(p["station_key"].unique())

    def sel(i, a, b):
        return (p["station_key"] == keys[i]) & (t >= pd.Timestamp(a)) & (t <= pd.Timestamp(b))

    p.loc[sel(0, "2016-01-04 10:00", "2016-01-04 11:00"), "pm25"] = 3.0
    p.loc[sel(1, "2016-01-05 10:00", "2016-01-05 10:00"), "pm25"] *= 4.0
    stuck = sel(2, "2016-01-06 00:00", "2016-01-06 20:00")
    p.loc[stuck, "pm25"] = p.loc[stuck, "pm25"].iloc[0]
    rise = (p["station_key"] != keys[2]) & (t >= pd.Timestamp("2016-01-06 00:00")) & (t <= pd.Timestamp("2016-01-06 20:00"))
    p.loc[rise, "pm25"] = (p.loc[rise, "pm25"] * (1.0 + (t[rise] - pd.Timestamp("2016-01-06")).dt.total_seconds() / 3600 / 20)).round()
    drift = sel(3, "2016-01-08 00:00", "2016-01-12 00:00")
    p.loc[drift, "pm25"] *= np.linspace(1.0, 1.8, int(drift.sum()))
    return p


@pytest.fixture(scope="module")
def scored_pair():
    panel = _inject(synthetic_panel(hours=24 * 14, seed=5))
    vs = _idw_station(panel)
    return panel, vs, score_panel(panel, vs)


def test_injected_faults_are_flagged(scored_pair):
    _, _, scored = scored_pair
    masks = detect(scored, TH)["causal"]
    assert masks["SPIKE_DROP"][:, 0].any()
    assert masks["SPIKE_UP"][:, 1].any()
    assert masks["STUCK"][:, 2].any()
    assert masks["DRIFT"][:, 3].any()


def test_causal_flags_ignore_future_changes(scored_pair):
    panel, vs, scored = scored_pair
    masks = detect(scored, TH)
    times = scored.arrays.times
    rng = np.random.default_rng(11)
    for cut in (times[60], times[24 * 5 + 10], times[24 * 9]):
        changed = panel.copy()
        future = changed["event_time_local"] > cut
        changed.loc[future, "pm25"] = rng.uniform(2, 900, int(future.sum())).round()
        changed.loc[future, "pm10"] = rng.uniform(2, 900, int(future.sum())).round()
        masks2 = detect(score_panel(changed, vs), TH)
        upto = np.asarray(times <= cut)
        for code in masks["causal"]:
            assert np.array_equal(masks["causal"][code][upto], masks2["causal"][code][upto]), (code, cut)
    # the offline mode is allowed to read the future, and here it does differ somewhere
    assert any(
        not np.array_equal(masks["offline"][c], masks2["offline"][c]) for c in masks["offline"]
    )


def test_spike_needs_gap_and_threshold():
    z = np.array([[-5.0], [-5.0], [5.0], [1.0]])
    obs = np.array([[3.0], [90.0], [300.0], [50.0]])
    virt = np.array([[100.0], [100.0], [100.0], [40.0]])
    drop, up = spike_masks(z, obs, virt, 4.0, 4.0, min_gap=20.0)
    assert drop[:, 0].tolist() == [True, False, False, False]
    assert up[:, 0].tolist() == [False, False, True, False]


def test_flat_run_and_stuck():
    x = np.array([10, 10, 11, 10, np.nan, 5, 5, 5, 5, 5, 9], dtype=float)
    start = flat_run_start(x, 1.0)
    assert start.tolist() == [0, 0, 0, 0, -1, 5, 5, 5, 5, 5, 10]
    pm = x[:, None]
    oth = np.linspace(0, 100, len(x))[:, None]
    causal, offline = stuck_masks(pm, oth, hours=4)
    assert causal[:, 0].tolist() == [False, False, False, True, False, False, False, False, True, True, False]
    assert offline[:4, 0].all() and offline[5:10, 0].all() and not offline[10, 0]
    flat_city = np.full_like(oth, 50.0)
    assert not stuck_masks(pm, flat_city, hours=4)[0].any()


def test_cusum_holds_on_missing_and_caps():
    z = np.array([[2.0], [np.nan], [2.0], [2.0], [2.0], [2.0], [2.0]])
    pos, neg = cusum_stats(z, h=2.0, k=0.5, clip=4.0, cap_factor=1.5)
    assert pos[:, 0].tolist() == [1.5, 1.5, 3.0, 3.0, 3.0, 3.0, 3.0]
    assert (neg == 0).all()
    causal, offline, _, _ = drift_masks(np.array([[0.0], [1.0], [1.0], [1.0], [1.0], [-1.0], [0.0]]), h=1.2)
    assert causal[:, 0].tolist() == [False, False, False, True, True, False, False]
    assert offline[:, 0].tolist() == [False, True, True, True, True, False, False]


def test_soft_flag_and_episodes():
    assert pm25_gt_pm10_mask(np.array([50.0, 50.0, np.nan]), np.array([30.0, 45.0, 10.0])).tolist() == [True, False, False]
    m = np.array([[True], [True], [False], [True], [False]])
    assert episode_ids(m)[:, 0].tolist() == [1, 1, 0, 2, 0]
    assert count_episodes(m, np.array([False, True, True, True, True])) == 2
    assert count_episodes(m, np.array([False, False, True, False, False])) == 0


def test_flags_long_schema(scored_pair):
    _, _, scored = scored_pair
    masks = detect(scored, TH)
    a = scored.arrays
    flags = flags_long(masks, a.times, a.station_keys, a.station_names, a.pm, scored.virtual, scored.z)
    assert {"station_key", "station_name", "event_time_local", "mode", "detector", "is_alarm",
            "observed_pm25", "virtual_pm25", "z", "alarm_episode_id"} <= set(flags.columns)
    assert not flags.duplicated(["station_key", "event_time_local", "mode", "detector"]).any()
    alarms = flags[flags["is_alarm"]]
    assert (alarms["alarm_episode_id"] != "").all()
    assert len(alarms[alarms["mode"] == "causal"].drop_duplicates(["station_key", "event_time_local"])) == int(
        alarm_union(masks["causal"]).sum()
    )

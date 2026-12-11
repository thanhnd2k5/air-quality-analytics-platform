"""MULTI_POLLUTANT (Isolation Forest, Data Guardian step A): causality, missing values,
threshold rule and guard, city-wide x3. No database, no network, no artifacts needed."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from src.quality import multi_pollutant as MP
from src.quality.detectors import count_episodes
from src.quality.monitor import stations_frame
from src.quality.synthetic import synthetic_panel
from src.quality.virtual_station import VirtualStation, neighbor_index, panel_arrays, z_scores


def _random_inputs(T=200, S=4, seed=0):
    rng = np.random.default_rng(seed)
    pol = {p: np.exp(rng.normal(4, 0.5, (T, S))) for p in MP.POLLUTANTS}
    for p in MP.POLLUTANTS:
        pol[p][rng.random((T, S)) < 0.1] = np.nan
    z = rng.normal(0, 1, (T, S))
    z[rng.random((T, S)) < 0.02] = np.nan
    fill = np.full((len(MP.POLLUTANTS), S), 4.0)
    return pol, z, fill


def test_features_never_read_after_t():
    pol, z, fill = _random_inputs()
    X, sc = MP.build_features(pol, z, fill)
    rng = np.random.default_rng(1)
    for t0 in (0, 57, 120, 198):
        pol2 = {p: v.copy() for p, v in pol.items()}
        z2 = z.copy()
        for p in pol2:
            pol2[p][t0 + 1 :] = np.where(rng.random(pol2[p][t0 + 1 :].shape) < 0.5, np.nan, 3000.0)
        z2[t0 + 1 :] = 99.0
        X2, sc2 = MP.build_features(pol2, z2, fill)
        np.testing.assert_array_equal(X[: t0 + 1], X2[: t0 + 1])
        np.testing.assert_array_equal(sc[: t0 + 1], sc2[: t0 + 1])


def test_missing_values_rule():
    T, S = 10, 1
    pol = {p: np.full((T, S), 100.0) for p in MP.POLLUTANTS}
    pol["pm25"][4, 0] = np.nan
    pol["co"][2:9, 0] = np.nan  # 7 missing hours, LOCF covers 3
    pol["co"][1, 0] = 400.0
    z = np.zeros((T, S))
    z[6, 0] = np.nan
    fill = np.full((len(MP.POLLUTANTS), S), 2.0)
    X, sc = MP.build_features(pol, z, fill)
    col = MP.FEATURE_NAMES.index
    assert not sc[4, 0] and sc[3, 0] and sc[5, 0]  # missing PM2.5 -> not scored
    assert X[2, 0, col("log_co")] == pytest.approx(np.log1p(400.0))  # LOCF from t-1
    assert X[4, 0, col("log_co")] == pytest.approx(np.log1p(400.0))  # 3 hours past the last reading
    assert X[5, 0, col("log_co")] == pytest.approx(2.0)  # beyond LOCF: train median
    assert X[9, 0, col("d1_log_co")] == 0.0  # t-1 missing -> no change
    assert X[5, 0, col("d1_log_pm25")] == 0.0  # PM2.5 at t-1 missing
    assert X[2, 0, col("d1_log_co")] == 0.0
    assert X[1, 0, col("d1_log_co")] == pytest.approx(np.log1p(400.0) - np.log1p(100.0))
    assert X[6, 0, col("z_virtual")] == 0.0
    assert np.isfinite(X).all()
    # a NaN z can never pass the gate
    score = np.ones((T, S))
    assert not MP.alarms(score, z, 0.5, "gated")[6, 0]


def test_select_threshold_rule():
    T, S = 50, 2
    score = np.full((T, S), 0.1)
    z = np.zeros((T, S))
    rows = np.ones(T, dtype=bool)
    score[[3, 4, 10, 20, 30], 0] = [0.9, 0.85, 0.8, 0.7, 0.6]  # 3+4 form one run
    z[[3, 4, 10, 20, 30], 0] = 5.0  # only these pass the gate
    out = MP.select_threshold(score, z, rows, "gated", budget=3)
    # 0.9, 0.85 -> 1 episode, 0.8 -> 2, 0.7 -> 3, 0.6 would be 4
    assert out["val_alarm_episodes"] == 3
    assert out["threshold"] == pytest.approx(0.65)
    assert count_episodes(MP.alarms(score, z, out["threshold"], "gated"), rows) == 3
    # the gate removes candidates: |z| < Z_GATE hours are never counted
    z2 = z.copy()
    z2[10, 0] = 0.0
    out2 = MP.select_threshold(score, z2, rows, "gated", budget=3)
    # 0.9+0.85, 0.7, 0.6 -> 3 episodes and no candidate is left: threshold = last kept
    assert out2["val_alarm_episodes"] == 3
    assert out2["threshold"] == pytest.approx(0.6)
    # ungated with a budget of 1: 0.9 and 0.85 are one run, 0.8 would be a second
    out3 = MP.select_threshold(score, z, rows, "ungated", budget=1)
    assert out3["val_alarm_episodes"] == 1 and out3["threshold"] == pytest.approx(0.825)


def test_threshold_guard(monkeypatch, tmp_path):
    path = tmp_path / "threshold_val.json"
    path.write_text(json.dumps({"selection": {"gated": {"threshold": 0.6}, "ungated": {"threshold": 0.7}}}))
    monkeypatch.setattr(MP, "IF_FROZEN_THRESHOLDS", None)
    with pytest.raises(RuntimeError, match="None"):
        MP.frozen_thresholds(path=path)
    monkeypatch.setattr(MP, "IF_FROZEN_THRESHOLDS", {"gated": 0.61, "ungated": 0.7})
    with pytest.raises(RuntimeError, match="differs"):
        MP.frozen_thresholds(path=path)
    monkeypatch.setattr(MP, "IF_FROZEN_THRESHOLDS", {"gated": 0.6, "ungated": 0.7})
    assert MP.frozen_thresholds(path=path) == {"gated": 0.6, "ungated": 0.7}
    with pytest.raises(RuntimeError, match="differs"):
        MP.check_against({"gated": 0.6, "ungated": 0.7}, {"gated": 0.6, "ungated": 0.70001}, "val recomputation")
    MP.check_against({"gated": 0.6, "ungated": 0.7}, {"gated": 0.6, "ungated": 0.7}, "val recomputation")


# ---------------------------------------------------------------------------
# City-wide x3 on a small synthetic panel (same construction as test_quality_city_event.py)
# ---------------------------------------------------------------------------

EVENT = (pd.Timestamp("2016-02-07 22:00"), pd.Timestamp("2016-02-08 03:00"))


def _same_level_panel() -> pd.DataFrame:
    p = synthetic_panel(hours=24 * 10, seed=3, start="2016-02-03 00:00:00")
    med = p.groupby("event_time_local")["pm25"].transform("median")
    ratio = (p["pm25"] / med).groupby(p["station_key"]).transform("median")
    p["pm25"] = (p["pm25"] / ratio).round()
    p["pm10"] = (p["pm25"] * 1.4).round()
    rng = np.random.default_rng(5)
    for col, level in (("co", 900.0), ("no2", 40.0), ("so2", 10.0), ("o3", 30.0)):
        p[col] = np.round(level * np.exp(rng.normal(0, 0.1, len(p))))
    return p


def _scale(p: pd.DataFrame, factor: float, station_key: int | None = None) -> pd.DataFrame:
    out = p.copy()
    sel = (out["event_time_local"] >= EVENT[0]) & (out["event_time_local"] <= EVENT[1])
    if station_key is not None:
        sel &= out["station_key"] == station_key
    out.loc[sel, ["pm25", "pm10"]] *= factor
    return out


def _idw(p: pd.DataFrame) -> VirtualStation:
    a = panel_arrays(p)
    return VirtualStation(
        method="idw3",
        station_keys=list(a.station_keys),
        station_names=list(a.station_names),
        neighbors=neighbor_index(a, stations_frame()),
        scale={(j, s): 0.15 for j in range(12) for s in ("winter", "spring", "summer", "autumn")},
    )


def _features(p: pd.DataFrame, vs: VirtualStation, fill=None):
    a = panel_arrays(p)
    _, _, z = z_scores(vs, a)
    pol = {"pm25": a.pm}
    for col in MP.POLLUTANTS[1:]:
        w = p.pivot(index="event_time_local", columns="station_key", values=col)
        pol[col] = w.reindex(index=a.times, columns=a.station_keys).to_numpy(dtype=float)
    if fill is None:
        fill = MP.train_fill_values(pol, np.ones(len(a.times), dtype=bool))
    X, sc = MP.build_features(pol, z, fill)
    window = np.asarray((a.times >= EVENT[0]) & (a.times <= EVENT[1] + pd.Timedelta(hours=1)))
    return a, X, sc, z, fill, window


def test_city_wide_x3_not_flagged_by_gated_forest():
    base = _same_level_panel()
    vs = _idw(base)
    a, X, sc, z, fill, window = _features(base, vs)
    model = MP.fit_forest(X, sc, np.ones(len(a.times), dtype=bool))
    s_base = MP.anomaly_score(model, X, sc)
    thr = float(np.nanquantile(s_base, 0.995))
    base_alarm = MP.alarms(s_base, z, thr, "gated")

    _, Xc, scc, zc, _, _ = _features(_scale(base, 3.0), vs, fill)
    s_city = MP.anomaly_score(model, Xc, scc)
    new_city = MP.alarms(s_city, zc, thr, "gated") & ~base_alarm
    assert not new_city.any(), "a city-wide x3 must not add any gated alarm"
    assert np.nanmax(np.abs(zc[window])) < MP.Z_GATE
    # Without the gate the forest does see the jump: the 1-hour change and the
    # PM2.5/CO ratio move at every station. The gate is what keeps it quiet.
    assert (s_city[window] >= thr).any()

    # control: the same x3 at ONE station passes the gate and is flagged there
    key = int(sorted(base["station_key"].unique())[4])
    a1, X1, sc1, z1, _, _ = _features(_scale(base, 3.0, key), vs, fill)
    s_one = MP.anomaly_score(model, X1, sc1)
    j = list(a1.station_keys).index(key)
    assert (MP.alarms(s_one, z1, thr, "gated") & ~base_alarm)[window, j].any()

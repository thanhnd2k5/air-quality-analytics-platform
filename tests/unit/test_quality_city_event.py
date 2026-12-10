"""Acceptance (plan §3.2, §3.8): a city-wide event is not a broken sensor.

"Cả 12 trạm cùng tăng gấp 3" for a few hours (e.g. Tết fireworks): the virtual
station is built from the other stations, so it rises with the city, every
station's z stays small and nothing is flagged. A control with the same x3 at
ONE station shows the check is not vacuous.

Two settings:
- self-contained: IDW virtual station and the sensitive test thresholds (k=4),
  on a synthetic panel whose stations share one level (so IDW is unbiased);
- production: the fitted virtual station (models/quality/virtual_station.joblib)
  with the frozen thresholds from constants.py; skipped when the model is absent.
  At the frozen k=12 a single-station x3 is not flagged either (injected SPIKE
  recall is low, artifacts/quality/injection_results.csv), so that control uses x10.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quality import constants as C
from src.quality.detectors import Thresholds, alarm_union
from src.quality.monitor import detect, score_panel, stations_frame
from src.quality.synthetic import synthetic_panel
from src.quality.virtual_station import VirtualStation, neighbor_index, panel_arrays

SENSITIVE = Thresholds(k_drop=4.0, k_up=4.0, stuck_hours=4, cusum_h=20.0, or_frozen_causal=True)
EVENT = (pd.Timestamp("2016-02-07 22:00"), pd.Timestamp("2016-02-08 03:00"))  # Tết 2016 eve


def _same_level_panel() -> pd.DataFrame:
    """Synthetic panel with each station rescaled to the city median level."""
    p = synthetic_panel(hours=24 * 10, seed=3, start="2016-02-03 00:00:00")
    med = p.groupby("event_time_local")["pm25"].transform("median")
    ratio = (p["pm25"] / med).groupby(p["station_key"]).transform("median")
    p["pm25"] = (p["pm25"] / ratio).round()
    p["pm10"] = (p["pm25"] * 1.4).round()
    return p


def _event_rows(p: pd.DataFrame) -> pd.Series:
    t = p["event_time_local"]
    return (t >= EVENT[0]) & (t <= EVENT[1])


def _scale(p: pd.DataFrame, factor: float, station_key: int | None = None) -> pd.DataFrame:
    out = p.copy()
    sel = _event_rows(out)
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


def _alarms(p: pd.DataFrame, vs: VirtualStation, th: Thresholds):
    scored = score_panel(p, vs)
    masks = detect(scored, th)["causal"]
    window = np.asarray((scored.arrays.times >= EVENT[0]) & (scored.arrays.times <= EVENT[1]))
    return scored, masks, alarm_union(masks), window


def test_city_wide_x3_not_flagged_idw_sensitive():
    base = _same_level_panel()
    vs = _idw(base)
    _, _, u_base, _ = _alarms(base, vs, SENSITIVE)
    s_city, _, u_city, window = _alarms(_scale(base, 3.0), vs, SENSITIVE)
    assert not u_base.any()
    assert not u_city.any(), "a city-wide x3 must not raise any alarm"
    assert np.nanmax(np.abs(s_city.z[window])) < SENSITIVE.k_up
    # control: the same x3 at one station is flagged there
    key = int(sorted(base["station_key"].unique())[4])
    s_one, m_one, _, window = _alarms(_scale(base, 3.0, key), vs, SENSITIVE)
    j = list(s_one.arrays.station_keys).index(key)
    assert m_one["SPIKE_UP"][window, j].any()


def test_city_wide_x3_not_flagged_fitted_station_frozen_thresholds():
    if not C.VIRTUAL_MODEL.is_file() or C.FROZEN_THRESHOLDS is None:
        pytest.skip("fitted virtual station or frozen thresholds missing")
    from src.quality.monitor import load_virtual_station

    vs = load_virtual_station()
    th = Thresholds(**C.FROZEN_THRESHOLDS)
    base = synthetic_panel(hours=24 * 10, seed=3, start="2016-02-03 00:00:00")
    _, _, u_base, _ = _alarms(base, vs, th)
    _, _, u_city, _ = _alarms(_scale(base, 3.0), vs, th)
    assert not (u_city & ~u_base).any(), "a city-wide x3 must not add any alarm"
    key = int(sorted(base["station_key"].unique())[4])
    s_one, m_one, _, window = _alarms(_scale(base, 10.0, key), vs, th)
    j = list(s_one.arrays.station_keys).index(key)
    assert m_one["SPIKE_UP"][window, j].any()

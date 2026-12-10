"""Synthetic hourly panels (real station names, fake values) for unit tests and smoke runs."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.quality.panel import station_keys
from src.quality.virtual_station import WD_DEG


def synthetic_panel(hours: int = 24 * 15, seed: int = 0, start: str = "2016-01-01 00:00:00") -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    keys = station_keys().sort_values("station_key").reset_index(drop=True)
    times = pd.date_range(start, periods=hours, freq="h")
    common = np.exp(np.clip(np.cumsum(rng.normal(0, 0.05, hours)), -1.0, 1.0) + 4.8)
    rows = []
    compass = list(WD_DEG)
    for i, row in keys.iterrows():
        factor = 0.8 + 0.04 * i
        pm = np.round(common * factor * np.exp(rng.normal(0, 0.1, hours)))
        rows.append(
            pd.DataFrame(
                {
                    "station_key": int(row.station_key),
                    "station_name": row.station_name,
                    "event_time_local": times,
                    "pm25": pm.astype(float),
                    "pm10": np.round(pm * 1.4),
                    "so2": 10.0,
                    "no2": 40.0,
                    "co": 900.0,
                    "o3": 30.0,
                    "temp": rng.normal(0, 5, hours),
                    "pres": 1020 + rng.normal(0, 3, hours),
                    "dewp": rng.normal(-10, 3, hours),
                    "rain": 0.0,
                    "wd": pd.array(rng.choice(compass, hours), dtype="string"),
                    "wspm": np.abs(rng.normal(2, 1, hours)),
                }
            )
        )
    return pd.concat(rows, ignore_index=True)

"""Tests for src/weather_forecast/gefs.py (no network)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from src.weather_forecast.gefs import (
    VARIABLE_BY_NAME,
    add_local_times,
    file_url,
    merge_ranges,
    n_runs,
    nearest_grid,
    parse_idx,
    select_messages,
    usable_at,
)

# Lines as served in s3://noaa-gefs-retrospective (2013-03-01 00 UTC, c00).
UGRD_IDX = """\
1:0:d=2013030100:UGRD:10 m above ground:3 hour fcst:ENS=low-res ctl
2:807482:d=2013030100:UGRD:100 m above ground:3 hour fcst:ENS=low-res ctl
3:1624189:d=2013030100:UGRD:10 m above ground:6 hour fcst:ENS=low-res ctl
4:2430237:d=2013030100:UGRD:100 m above ground:6 hour fcst:ENS=low-res ctl
5:3240000:d=2013030100:UGRD:10 m above ground:75 hour fcst:ENS=low-res ctl
"""
APCP_IDX = """\
1:0:d=2013030100:APCP:surface:0-3 hour acc fcst:ENS=low-res ctl
2:231699:d=2013030100:APCP:surface:0-6 hour acc fcst:ENS=low-res ctl
3:559141:d=2013030100:APCP:surface:6-9 hour acc fcst:ENS=low-res ctl
"""


def test_file_url_layout():
    url = file_url(VARIABLE_BY_NAME["t2m_k"], date(2013, 3, 1))
    assert url == (
        "https://noaa-gefs-retrospective.s3.amazonaws.com/GEFSv12/reforecast/2013/"
        "2013030100/c00/Days:1-10/tmp_2m_2013030100_c00.grib2"
    )


def test_parse_idx_offsets_and_leads():
    idx = parse_idx(UGRD_IDX, total_size=4_000_000)
    assert list(idx["lead_h"]) == [3, 3, 6, 6, 75]
    assert idx.loc[0, "end"] == 807481
    assert idx.loc[4, "end"] == 3_999_999
    assert idx["nbytes"].sum() == 4_000_000
    apcp = parse_idx(APCP_IDX)
    assert list(apcp["acc_start_h"]) == [0, 0, 6]
    assert list(apcp["lead_h"]) == [3, 6, 9]
    assert pd.isna(apcp.loc[2, "end"])  # size unknown for the last message


def test_select_messages_keeps_10m_and_max_lead():
    idx = parse_idx(UGRD_IDX, total_size=4_000_000)
    got = select_messages(idx, VARIABLE_BY_NAME["u10_m_s"], max_lead_h=72)
    assert list(got["msg"]) == [1, 3]
    assert (got["level"] == "10 m above ground").all()


def test_merge_ranges_joins_contiguous_messages():
    idx = parse_idx(APCP_IDX, total_size=800_000)
    assert merge_ranges(idx) == [(0, 799_999)]
    idx = parse_idx(UGRD_IDX, total_size=4_000_000)
    ten_m = select_messages(idx, VARIABLE_BY_NAME["u10_m_s"], max_lead_h=72)
    assert merge_ranges(ten_m) == [(0, 807_481), (1_624_189, 2_430_236)]
    with pytest.raises(ValueError):
        merge_ranges(parse_idx(APCP_IDX))


def test_n_runs_covers_the_lookback():
    # 2013-03-01 origins need runs from 2013-02-26 (72 h earlier).
    assert n_runs("2013-03-01 00:00:00", "2016-12-31 23:00:00", 72) == 1405
    assert n_runs("2016-01-01 00:00:00", "2016-01-01 23:00:00", 0) == 1


def test_nearest_grid_for_dongsi():
    assert nearest_grid(39.929, 116.417) == (40.0, 116.5)


def test_local_times_and_no_peeking():
    points = pd.DataFrame(
        {
            "issue_time_utc": pd.to_datetime(["2016-01-14 00:00", "2016-01-15 00:00", "2016-01-15 00:00"]),
            "lead_h": [33, 3, 9],
            "value": [1.0, 2.0, 3.0],
        }
    )
    out = add_local_times(points, availability_lag_h=6)
    assert out.loc[1, "issue_time_local"] == pd.Timestamp("2016-01-15 08:00")
    assert out.loc[1, "valid_time_local"] == pd.Timestamp("2016-01-15 11:00")
    assert out.loc[1, "available_time_local"] == pd.Timestamp("2016-01-15 14:00")
    # At 13:00 local the 15 Jan run is not available yet: only the 14 Jan run is usable.
    early = usable_at(out, "2016-01-15 13:00")
    assert list(early["value"]) == [1.0]
    # At 14:00 the 15 Jan run is available; only its rows valid after 14:00 remain.
    late = usable_at(out, "2016-01-15 14:00")
    assert list(late["value"]) == [3.0]
    both = usable_at(out, "2016-01-15 14:00", latest_only=False)
    assert sorted(both["value"]) == [1.0, 3.0]

"""Tests for the US Embassy witness (src/quality/witness.py)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quality.witness import (
    lag_alignment,
    load_uci394_beijing,
    normal_gap,
    season_of,
    vote_shares,
    witness_votes,
)


def _hours(start: str, n: int) -> pd.DatetimeIndex:
    return pd.date_range(start, periods=n, freq="h")


def _setup(n: int = 24 * 400, ratio: float = 1.2, seed: int = 0):
    """Station and witness over train + some val hours; witness = ratio × station × noise."""
    rng = np.random.default_rng(seed)
    idx = _hours("2015-01-01", n)
    station = pd.Series(np.exp(rng.normal(4.0, 0.8, n)), index=idx)
    noise = np.exp(rng.normal(0.0, 0.1, n))
    us = (station + 1.0) * ratio * noise - 1.0
    virtual = station * np.exp(rng.normal(0.0, 0.05, n))
    return idx, station, pd.Series(us, index=idx), pd.Series(virtual, index=idx)


def test_season_of_maps_months():
    got = season_of(pd.to_datetime(["2015-01-05", "2015-04-01", "2015-07-01", "2015-10-01", "2015-12-31"]))
    assert list(got) == ["winter", "spring", "summer", "autumn", "winter"]


def test_witness_sides_with_virtual_when_station_collapses():
    idx, station, us, virtual = _setup()
    t = pd.Timestamp("2015-02-10 15:00")
    station = station.copy()
    virtual = virtual.copy()
    us = us.copy()
    virtual[t] = 400.0
    us[t] = 401.0 * 1.2 - 1.0
    station[t] = 3.0  # collapsed reading
    flags = pd.DataFrame({"event_time_local": [t]})
    out = witness_votes(flags, us, station, virtual)
    assert out.loc[0, "vote"] == "virtual"
    assert out.loc[0, "vote_strict"] == "virtual"
    assert abs(out.loc[0, "z_virtual"]) < 1.0
    assert out.loc[0, "z_station"] > 10


def test_witness_sides_with_station_on_a_real_local_drop():
    idx, station, us, virtual = _setup()
    t = pd.Timestamp("2015-05-10 09:00")
    station, us, virtual = station.copy(), us.copy(), virtual.copy()
    station[t] = 20.0
    us[t] = 21.0 * 1.2 - 1.0
    virtual[t] = 250.0
    out = witness_votes(pd.DataFrame({"event_time_local": [t]}), us, station, virtual)
    assert out.loc[0, "vote"] == "station"
    assert out.loc[0, "vote_strict"] == "station"


def test_undecided_when_station_and_virtual_agree():
    idx, station, us, virtual = _setup()
    t = pd.Timestamp("2015-03-01 00:00")
    station, virtual = station.copy(), virtual.copy()
    station[t] = 100.0
    virtual[t] = 105.0
    out = witness_votes(pd.DataFrame({"event_time_local": [t]}), us, station, virtual)
    assert out.loc[0, "vote"] == "undecided"


def test_missing_values_get_their_own_vote():
    idx, station, us, virtual = _setup()
    t1, t2, t3 = idx[100], idx[200], idx[300]
    station, us, virtual = station.copy(), us.copy(), virtual.copy()
    us[t1] = np.nan
    virtual[t2] = np.nan
    station[t3] = np.nan
    out = witness_votes(pd.DataFrame({"event_time_local": [t1, t2, t3]}), us, station, virtual)
    assert list(out["vote"]) == ["no_witness", "no_virtual", "no_observed"]


def test_normal_gap_uses_train_only_and_excludes_flags():
    idx, station, us, virtual = _setup()
    base = normal_gap(us, station, train_end="2015-12-31 23:00:00")
    # Changing every hour after train must not move the reference.
    late = us.copy()
    late[late.index > pd.Timestamp("2015-12-31 23:00")] *= 50
    assert normal_gap(late, station, train_end="2015-12-31 23:00:00").equals(base)
    # The gap is log(1.2) by construction.
    assert np.allclose(base["gap_ref"], np.log(1.2), atol=0.02)
    # A flagged hour with an extreme gap is left out of the reference.
    t = idx[50]
    spiked = us.copy()
    spiked[t] = 1e6
    with_flag = normal_gap(spiked, station, train_end="2015-12-31 23:00:00", exclude=[t])
    without_flag = normal_gap(us.drop(t), station.drop(t), train_end="2015-12-31 23:00:00")
    assert np.allclose(with_flag["gap_ref"], without_flag["gap_ref"])


def test_lag_alignment_finds_the_shift():
    idx = _hours("2014-01-01", 500)
    rng = np.random.default_rng(1)
    ref = pd.Series(np.round(np.exp(rng.normal(4, 1, 500))), index=idx)
    # candidate labels are one hour earlier: candidate(t - 1) == ref(t)
    cand = pd.Series(ref.to_numpy(), index=idx - pd.Timedelta(hours=1))
    table = lag_alignment(ref, cand)
    best = table.loc[table["identical_share"].idxmax()]
    assert int(best["lag_h"]) == -1
    assert best["identical_share"] == pytest.approx(1.0)
    assert best["pearson_r_dlog1p"] == pytest.approx(1.0)


def test_load_uci394_shifts_labels_and_checks_columns(tmp_path):
    csv = tmp_path / "beijing.csv"
    csv.write_text(
        "No,year,month,day,hour,season,PM_Dongsi,PM_Dongsihuan,PM_Nongzhanguan,PM_US Post,DEWP,HUMI,PRES,TEMP,cbwd,Iws,precipitation,Iprec\n"
        "1,2013,3,1,0,1,10,NA,12,15,-5,40,1020,2,NW,1.0,0,0\n"
        "2,2013,3,1,1,1,11,NA,13,NA,-5,40,1020,2,NW,1.0,0,0\n",
        encoding="utf-8",
    )
    out = load_uci394_beijing(csv)
    assert list(out.columns) == ["us_post", "Dongsi", "Nongzhanguan", "Dongsihuan"]
    assert out.index[0] == pd.Timestamp("2013-03-01 01:00")
    assert out["us_post"].iloc[0] == 15 and np.isnan(out["us_post"].iloc[1])
    bad = tmp_path / "bad.csv"
    bad.write_text("No,year,month,day,hour,PM_Dongsi\n1,2013,3,1,0,1\n", encoding="utf-8")
    with pytest.raises(KeyError):
        load_uci394_beijing(bad)


def test_vote_shares_counts_decided_only():
    votes = pd.DataFrame(
        {
            "vote": ["virtual", "virtual", "station", "undecided", "no_witness"],
            "vote_strict": ["virtual", "neither", "station", "undecided", "no_witness"],
        }
    )
    got = vote_shares(votes)
    assert got["n_decided"] == 3
    assert got["share_virtual"] == pytest.approx(2 / 3)
    assert got["strict_share_virtual"] == pytest.approx(1 / 2)
    assert got["n_with_witness"] == 4


def test_matched_expectation_uses_same_direction_and_separation_bin():
    from src.quality.witness import background_table, matched_expectation

    control = pd.DataFrame(
        {
            "observed_pm25": [10.0, 10.0, 10.0, 10.0, 200.0, 200.0],
            "virtual_pm25": [100.0, 100.0, 100.0, 100.0, 20.0, 20.0],
            "separation": [5.0, 5.0, 5.0, 5.0, 5.0, 5.0],
            "vote": ["virtual", "virtual", "virtual", "station", "station", "station"],
        }
    )
    background = background_table(control)
    low = background[background["direction"].eq("station_low")].iloc[0]
    assert low["n"] == 4 and low["share_virtual"] == pytest.approx(0.75)
    flags = pd.DataFrame(
        {
            "observed_pm25": [5.0, 300.0, 5.0],
            "virtual_pm25": [90.0, 30.0, 90.0],
            "separation": [5.5, 4.5, 50.0],
            "vote": ["virtual", "station", "virtual"],
        }
    )
    got = matched_expectation(flags, background)
    assert got["n_decided"] == 3
    assert got["observed_virtual"] == 2
    assert got["expected_virtual"] == pytest.approx(0.75 + 0.0)
    assert got["n_unmatched_bins"] == 1  # separation 50 has no background hour
    assert got["n_matched"] == 2
    assert got["observed_virtual_matched"] == 1  # observed and expected cover the same flags
    assert got["min_background_n"] == 2


def test_h1_inputs_read_detector_alarm_and_dedupe_virtual(tmp_path):
    from src.quality import witness

    t = pd.Timestamp("2014-01-01 05:00")
    flags = pd.DataFrame(
        {
            "station_key": np.array([4, 4], dtype=np.int16),
            "station_name": ["Dongsi", "Dongsi"],
            "event_time_local": [t, t],
            "mode": ["causal", "causal"],
            "detector": ["SPIKE_DROP", "PM25_GT_PM10"],
            "is_alarm": [True, False],
            "observed_pm25": np.float32([3, 3]),
            "virtual_pm25": np.float32([150, 150]),
            "z": np.float32([-9, -9]),
            "alarm_episode_id": ["4-causal-1", ""],
        }
    )
    virtual = pd.DataFrame(
        {
            "station_key": [4, 4],
            "event_time_local": [t, t],
            "observed_pm25": [3.0, 3.0],
            "virtual_pm25": [150.0, 140.0],
            "mode": ["offline", "causal"],
        }
    )
    fp, vp = tmp_path / "flags.parquet", tmp_path / "virtual.parquet"
    flags.to_parquet(fp, index=False)
    virtual.to_parquet(vp, index=False)
    got_flags, got_virtual = witness._h1_inputs(fp, vp)
    assert list(got_flags["reason"]) == ["SPIKE_DROP", "PM25_GT_PM10"]
    assert list(got_flags["is_alarm"]) == [True, False]
    assert len(got_virtual) == 1
    assert got_virtual["station_name"].iloc[0] == "Dongsi"
    assert got_virtual["virtual_pm25"].iloc[0] == 140.0  # causal row preferred

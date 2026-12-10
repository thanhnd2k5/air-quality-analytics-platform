"""src/quality/persist.py: frame building, column order, expected totals, COPY wiring.

No database: the load test uses a fake connection and blocks psycopg2.connect.
"""

from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from src.quality import persist as P


def _flags() -> pd.DataFrame:
    # Columns deliberately out of order, plus an extra column that must be dropped.
    return pd.DataFrame(
        {
            "z": np.array([-26.0, 0.1, 13.1], dtype="float32"),
            "station_name": ["Wanshouxigong", "Aotizhongxin", "Aotizhongxin"],
            "station_key": np.array([12, 1, 1], dtype="int16"),
            "event_time_local": pd.to_datetime(["2016-12-20 15:00", "2013-03-12 09:00", "2013-05-16 11:00"]),
            "mode": ["causal", "causal", "causal"],
            "detector": ["SPIKE_DROP", "PM25_GT_PM10", "PM25_GT_PM10"],
            "is_alarm": [True, False, False],
            "observed_pm25": np.array([3.0, 116.0, 665.0], dtype="float32"),
            "virtual_pm25": np.array([461.0, 114.143799, 84.14727], dtype="float32"),
            "alarm_episode_id": ["12-causal-31", "", "1-causal-2"],
            "extra": [1, 2, 3],
        }
    )


def _virtual() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "pm25_used": np.array([461.0, np.nan], dtype="float32"),
            "station_key": np.array([12, 12], dtype="int16"),
            "event_time_local": pd.to_datetime(["2016-12-20 15:00", "2016-12-20 16:00"]),
            "observed_pm25": np.array([3.0, np.nan], dtype="float32"),
            "virtual_pm25": np.array([461.0, 459.0], dtype="float32"),
            "z": np.array([-26.0, np.nan], dtype="float32"),
            "alarm_causal": [True, False],
            "alarm_offline": [True, False],
        }
    )


REPORT = {
    "flags": {
        "flags_parquet_rows": 36211,
        "flags_rows_by_mode_detector": {
            "causal|DRIFT": 1407,
            "causal|PM25_GT_PM10": 14992,
            "causal|SPIKE_DROP": 158,
            "causal|SPIKE_UP": 21,
            "causal|STUCK": 282,
            "offline|DRIFT": 3384,
            "offline|PM25_GT_PM10": 14992,
            "offline|SPIKE_DROP": 209,
            "offline|SPIKE_UP": 21,
            "offline|STUCK": 745,
        },
        "alarm_rows_by_mode": {"causal": 1868, "offline": 4359},
        "alarm_station_hours_by_mode": {"causal": 1865, "offline": 4353},
        "alarm_episodes_by_mode": {"causal": 294, "offline": 373},
        "soft_rows_by_mode": {"causal": 14992, "offline": 14992},
        "virtual_series_rows": 420768,
        "substituted_station_hours_causal": 1865,
        "observed_station_hours": 412029,
        "real_data_2013_2016": {
            "causal_alarm_hours": 1818,
            "causal_alarm_episodes": 260,
            "offline_alarm_hours": 4290,
            "offline_alarm_episodes": 335,
            "observed_hours": 395301,
        },
        "created_at": "2026-12-10T15:04:02Z",
    }
}


def test_flags_frame_column_order_and_types():
    out = P.build_flags_frame(_flags())
    assert tuple(out.columns) == P.FLAGS_COLUMNS
    assert out["station_key"].tolist() == [12, 1, 1]
    assert out["observed_pm25"].dtype == np.float32  # copied as float32 -> real, no rounding
    assert out["is_alarm"].dtype == bool


def test_flags_frame_empty_episode_becomes_null_and_keeps_soft_rows():
    out = P.build_flags_frame(_flags())
    assert out["alarm_episode_id"].tolist() == ["12-causal-31", None, "1-causal-2"]
    # Soft PM25_GT_PM10 rows stay, with is_alarm false; a soft row at an alarm hour keeps the id.
    soft = out[out["detector"] == "PM25_GT_PM10"]
    assert len(soft) == 2 and not soft["is_alarm"].any()


def test_flags_frame_rejects_duplicate_grain_and_missing_columns():
    df = _flags()
    with pytest.raises(ValueError, match="duplicate"):
        P.build_flags_frame(pd.concat([df, df.iloc[[0]]], ignore_index=True))
    with pytest.raises(ValueError, match="lacks columns"):
        P.build_flags_frame(df.drop(columns=["mode"]))


def test_virtual_frame_column_order_and_nulls():
    out = P.build_virtual_frame(_virtual())
    assert tuple(out.columns) == P.VIRTUAL_COLUMNS
    assert out["pm25_used"].isna().tolist() == [False, True]
    with pytest.raises(ValueError, match="duplicate"):
        P.build_virtual_frame(pd.concat([_virtual(), _virtual()], ignore_index=True))


def test_copy_buffer_writes_exact_float32_and_empty_nulls():
    text = P.copy_buffer(P.build_flags_frame(_flags())).getvalue().splitlines()
    assert text[0] == "12,Wanshouxigong,2016-12-20 15:00:00,causal,SPIKE_DROP,True,3.0,461.0,-26.0,12-causal-31"
    assert text[1].endswith(",116.0,114.1438,0.1,")  # NULL episode = empty field
    vtext = P.copy_buffer(P.build_virtual_frame(_virtual())).getvalue().splitlines()
    assert vtext[1] == "12,2016-12-20 16:00:00,,459.0,,False,False,"


def test_expected_totals_cover_the_report():
    out = P.expected_totals(REPORT)
    assert tuple(out.columns) == P.EXPECTED_COLUMNS
    key = out.set_index(["metric", "mode", "reason_code"])["expected_value"]
    assert key[("flag_rows", "all", "all")] == 36211
    assert key[("flag_rows", "causal", "SPIKE_DROP")] == 158
    assert key[("alarm_rows", "causal", "all")] == 1868
    assert key[("alarm_station_hours", "offline", "all")] == 4353
    assert key[("alarm_episodes", "causal", "all")] == 294
    assert key[("soft_rows", "offline", "all")] == 14992
    assert key[("substituted_station_hours", "causal", "all")] == 1865
    assert key[("alarm_episodes_2013_2016", "offline", "all")] == 335
    assert key[("observed_station_hours_2013_2016", "all", "all")] == 395301
    # 4 scalars + 10 mode×detector + 4 sections × 2 modes + 5 real-data totals
    assert len(out) == 4 + 10 + 8 + 5
    assert not out.duplicated(["metric", "mode", "reason_code"]).any()
    # Alarm rows by mode equal the sum of the alarm detectors (the dbt test relies on both).
    for mode in ("causal", "offline"):
        alarm_detectors = sum(
            key[("flag_rows", mode, r)] for r in ("SPIKE_DROP", "SPIKE_UP", "STUCK", "DRIFT")
        )
        assert alarm_detectors == key[("alarm_rows", mode, "all")]
    assert set(out["report_created_at"]) == {"2026-12-10T15:04:02Z"}


def test_expected_totals_refuse_a_missing_total():
    broken = copy.deepcopy(REPORT)
    del broken["flags"]["real_data_2013_2016"]["observed_hours"]
    with pytest.raises(ValueError, match="observed_hours"):
        P.expected_totals(broken)
    with pytest.raises(ValueError, match="flags"):
        P.expected_totals({})


class _FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.log.append(("execute", sql))

    def copy_expert(self, sql, buf):
        self.log.append(("copy", sql, buf.getvalue()))


class _FakeConn:
    def __init__(self):
        self.log: list[tuple] = []
        self.committed = False
        self.rolled_back = False

    def cursor(self):
        return _FakeCursor(self.log)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def test_load_truncates_and_copies_three_tables_in_one_transaction(monkeypatch):
    import psycopg2

    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: pytest.fail("no DB in unit tests"))
    frames = {
        P.FLAGS_TABLE: P.build_flags_frame(_flags()),
        P.VIRTUAL_TABLE: P.build_virtual_frame(_virtual()),
        P.EXPECTED_TABLE: P.expected_totals(REPORT),
    }
    monkeypatch.setattr(P, "load_frames", lambda: frames)
    conn = _FakeConn()
    summary = P.load_quality_to_staging(conn)
    assert conn.committed and not conn.rolled_back
    executed = [entry[1] for entry in conn.log if entry[0] == "execute"]
    assert "create table if not exists staging.station_quality_flags_raw" in executed[0]
    assert executed[1:] == [f"truncate table {t}" for t in (P.FLAGS_TABLE, P.VIRTUAL_TABLE, P.EXPECTED_TABLE)]
    copies = [entry for entry in conn.log if entry[0] == "copy"]
    assert [c[1].split(" (")[0] for c in copies] == [f"COPY {t}" for t in frames]
    assert f"({', '.join(P.FLAGS_COLUMNS)})" in copies[0][1]
    assert len(copies[0][2].splitlines()) == 3
    assert summary["tables"] == {P.FLAGS_TABLE: 3, P.VIRTUAL_TABLE: 2, P.EXPECTED_TABLE: 27}
    assert summary["flag_rows_by_mode_alarm"] == {"causal|soft": 2, "causal|alarm": 1}


def test_load_rolls_back_on_error(monkeypatch):
    monkeypatch.setattr(P, "load_frames", lambda: {P.FLAGS_TABLE: P.build_flags_frame(_flags())})
    conn = _FakeConn()

    def boom(sql, buf):
        raise RuntimeError("copy failed")

    monkeypatch.setattr(_FakeCursor, "copy_expert", lambda self, sql, buf: boom(sql, buf))
    with pytest.raises(RuntimeError, match="copy failed"):
        P.load_quality_to_staging(conn)
    assert conn.rolled_back and not conn.committed

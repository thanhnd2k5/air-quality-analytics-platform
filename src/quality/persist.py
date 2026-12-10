"""Load the H1 station-quality artifacts into staging for the dbt models (plan §3.5).

Write–Audit–Publish: this module only *writes* three raw tables (TRUNCATE + COPY, like
``src/classification/persist.py``). dbt then *audits* them (grain, reasons in the dim,
every flag on a fact row, totals equal to ``quality_report.json``) and *publishes*
``dwh.fact_quality_alarm``, ``mart.mart_station_quality_daily`` and
``mart.v_air_quality_hourly_audited``.

Tables:
    staging.station_quality_flags_raw     1:1 artifacts/quality/flags.parquet
                                          (station × hour × mode × reason, alarms and the soft flag)
    staging.station_quality_virtual_raw   1:1 artifacts/quality/virtual_series.parquet
                                          (every station-hour: observed, virtual, z, alarms, pm25_used)
    staging.station_quality_expected_raw  the totals of quality_report.json section ``flags``,
                                          one row per (metric, mode, reason_code), for the dbt test

Values are copied as they are: float32 columns go to ``real`` (no rounding), the empty
``alarm_episode_id`` of soft-only hours becomes NULL.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts" / "quality"
FLAGS_PATH = OUT / "flags.parquet"
VIRTUAL_PATH = OUT / "virtual_series.parquet"
REPORT_PATH = OUT / "quality_report.json"

FLAGS_TABLE = "staging.station_quality_flags_raw"
VIRTUAL_TABLE = "staging.station_quality_virtual_raw"
EXPECTED_TABLE = "staging.station_quality_expected_raw"

ALL = "all"  # mode / reason_code of a total that is not split by that column

DDL = """
create schema if not exists staging;

create table if not exists staging.station_quality_flags_raw (
    station_key integer not null,
    station_name text not null,
    event_time_local timestamp not null,
    mode text not null,
    detector text not null,
    is_alarm boolean not null,
    observed_pm25 real,
    virtual_pm25 real,
    z real,
    alarm_episode_id text,
    primary key (station_key, event_time_local, mode, detector)
);

create table if not exists staging.station_quality_virtual_raw (
    station_key integer not null,
    event_time_local timestamp not null,
    observed_pm25 real,
    virtual_pm25 real,
    z real,
    alarm_causal boolean not null,
    alarm_offline boolean not null,
    pm25_used real,
    primary key (station_key, event_time_local)
);

create table if not exists staging.station_quality_expected_raw (
    metric text not null,
    mode text not null,
    reason_code text not null,
    expected_value bigint not null,
    report_key text not null,
    report_created_at text,
    primary key (metric, mode, reason_code)
);
"""

FLAGS_COLUMNS = (
    "station_key",
    "station_name",
    "event_time_local",
    "mode",
    "detector",
    "is_alarm",
    "observed_pm25",
    "virtual_pm25",
    "z",
    "alarm_episode_id",
)

VIRTUAL_COLUMNS = (
    "station_key",
    "event_time_local",
    "observed_pm25",
    "virtual_pm25",
    "z",
    "alarm_causal",
    "alarm_offline",
    "pm25_used",
)

EXPECTED_COLUMNS = (
    "metric",
    "mode",
    "reason_code",
    "expected_value",
    "report_key",
    "report_created_at",
)

# report["flags"][section] keyed by mode -> metric name in the expected table.
_BY_MODE = {
    "alarm_rows_by_mode": "alarm_rows",
    "alarm_station_hours_by_mode": "alarm_station_hours",
    "alarm_episodes_by_mode": "alarm_episodes",
    "soft_rows_by_mode": "soft_rows",
}
# report["flags"] scalars -> (metric, mode).
_SCALARS = {
    "flags_parquet_rows": ("flag_rows", ALL),
    "virtual_series_rows": ("virtual_rows", ALL),
    "observed_station_hours": ("observed_station_hours", ALL),
    "substituted_station_hours_causal": ("substituted_station_hours", "causal"),
}
# report["flags"]["real_data_2013_2016"] -> (metric, mode).
_REAL_2013_2016 = {
    "causal_alarm_hours": ("alarm_station_hours_2013_2016", "causal"),
    "causal_alarm_episodes": ("alarm_episodes_2013_2016", "causal"),
    "offline_alarm_hours": ("alarm_station_hours_2013_2016", "offline"),
    "offline_alarm_episodes": ("alarm_episodes_2013_2016", "offline"),
    "observed_hours": ("observed_station_hours_2013_2016", ALL),
}


def _float32_or_null(s: pd.Series) -> pd.Series:
    """Keep float32 (its CSV text is the shortest exact float32 repr, read back by ``real``)."""
    return s.astype("float32")


def build_flags_frame(df: pd.DataFrame) -> pd.DataFrame:
    """flags.parquet -> COPY frame in FLAGS_COLUMNS order. Empty episode id -> NULL."""
    missing = [c for c in FLAGS_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"flags frame lacks columns {missing}")
    episode = df["alarm_episode_id"].astype("object")
    episode = episode.where(episode.notna() & (episode.astype(str).str.len() > 0), None)
    out = pd.DataFrame(
        {
            "station_key": df["station_key"].astype(int),
            "station_name": df["station_name"].astype(str),
            "event_time_local": pd.to_datetime(df["event_time_local"]),
            "mode": df["mode"].astype(str),
            "detector": df["detector"].astype(str),
            "is_alarm": df["is_alarm"].astype(bool),
            "observed_pm25": _float32_or_null(df["observed_pm25"]),
            "virtual_pm25": _float32_or_null(df["virtual_pm25"]),
            "z": _float32_or_null(df["z"]),
            "alarm_episode_id": episode,
        }
    )
    dupes = out.duplicated(subset=["station_key", "event_time_local", "mode", "detector"])
    if dupes.any():
        raise ValueError(f"flags frame has {int(dupes.sum())} duplicate station × hour × mode × reason rows")
    return out.loc[:, list(FLAGS_COLUMNS)].reset_index(drop=True)


def build_virtual_frame(df: pd.DataFrame) -> pd.DataFrame:
    """virtual_series.parquet -> COPY frame in VIRTUAL_COLUMNS order."""
    missing = [c for c in VIRTUAL_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"virtual frame lacks columns {missing}")
    out = pd.DataFrame(
        {
            "station_key": df["station_key"].astype(int),
            "event_time_local": pd.to_datetime(df["event_time_local"]),
            "observed_pm25": _float32_or_null(df["observed_pm25"]),
            "virtual_pm25": _float32_or_null(df["virtual_pm25"]),
            "z": _float32_or_null(df["z"]),
            "alarm_causal": df["alarm_causal"].astype(bool),
            "alarm_offline": df["alarm_offline"].astype(bool),
            "pm25_used": _float32_or_null(df["pm25_used"]),
        }
    )
    dupes = out.duplicated(subset=["station_key", "event_time_local"])
    if dupes.any():
        raise ValueError(f"virtual frame has {int(dupes.sum())} duplicate station × hour rows")
    return out.loc[:, list(VIRTUAL_COLUMNS)].reset_index(drop=True)


def expected_totals(report: dict[str, Any]) -> pd.DataFrame:
    """quality_report.json -> one row per (metric, mode, reason_code) with the expected count.

    Every total the dbt test ``quality_totals_match_report`` recomputes is listed here; a
    total missing from the report raises, so the test never compares against nothing.
    """
    flags = report.get("flags")
    if not isinstance(flags, dict):
        raise ValueError("quality_report.json has no 'flags' section (run --stage flag first)")
    created = flags.get("created_at")
    rows: list[dict[str, Any]] = []

    def add(metric: str, mode: str, reason: str, value: Any, key: str) -> None:
        if value is None:
            raise ValueError(f"quality_report.json flags.{key} is missing")
        rows.append(
            {
                "metric": metric,
                "mode": mode,
                "reason_code": reason,
                "expected_value": int(value),
                "report_key": f"flags.{key}",
                "report_created_at": created,
            }
        )

    for key, (metric, mode) in _SCALARS.items():
        add(metric, mode, ALL, flags.get(key), key)
    by_md = flags.get("flags_rows_by_mode_detector") or {}
    if not by_md:
        raise ValueError("quality_report.json flags.flags_rows_by_mode_detector is missing")
    for md, value in sorted(by_md.items()):
        mode, reason = md.split("|", 1)
        add("flag_rows", mode, reason, value, f"flags_rows_by_mode_detector.{md}")
    for section, metric in _BY_MODE.items():
        per_mode = flags.get(section) or {}
        if not per_mode:
            raise ValueError(f"quality_report.json flags.{section} is missing")
        for mode, value in sorted(per_mode.items()):
            add(metric, mode, ALL, value, f"{section}.{mode}")
    real = flags.get("real_data_2013_2016") or {}
    for key, (metric, mode) in _REAL_2013_2016.items():
        add(metric, mode, ALL, real.get(key), f"real_data_2013_2016.{key}")

    out = pd.DataFrame(rows, columns=list(EXPECTED_COLUMNS))
    dupes = out.duplicated(subset=["metric", "mode", "reason_code"])
    if dupes.any():
        raise ValueError("expected totals have duplicate (metric, mode, reason_code) rows")
    return out


def read_report(path: Path = REPORT_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_frames() -> dict[str, pd.DataFrame]:
    for path in (FLAGS_PATH, VIRTUAL_PATH, REPORT_PATH):
        if not path.is_file():
            raise FileNotFoundError(
                f"Missing {path.relative_to(ROOT)} — run scripts/run_quality_monitor.py --stage flag"
            )
    return {
        FLAGS_TABLE: build_flags_frame(pd.read_parquet(FLAGS_PATH)),
        VIRTUAL_TABLE: build_virtual_frame(pd.read_parquet(VIRTUAL_PATH)),
        EXPECTED_TABLE: expected_totals(read_report()),
    }


COLUMNS_BY_TABLE = {
    FLAGS_TABLE: FLAGS_COLUMNS,
    VIRTUAL_TABLE: VIRTUAL_COLUMNS,
    EXPECTED_TABLE: EXPECTED_COLUMNS,
}


def copy_buffer(df: pd.DataFrame) -> io.StringIO:
    """CSV for COPY ... (FORMAT csv, NULL ''): no header, NaN/None as an empty field."""
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="", quoting=csv.QUOTE_MINIMAL,
              date_format="%Y-%m-%d %H:%M:%S")
    buf.seek(0)
    return buf


def load_quality_to_staging(conn=None) -> dict[str, Any]:
    """TRUNCATE + COPY the three raw tables in one transaction."""
    frames = load_frames()
    owned = conn is None
    if owned:
        from src.staging.load import connect

        conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(DDL)
            for table, df in frames.items():
                cols = COLUMNS_BY_TABLE[table]
                cur.execute(f"truncate table {table}")
                cur.copy_expert(
                    f"COPY {table} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, NULL '')",
                    copy_buffer(df),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if owned:
            conn.close()
    flags = frames[FLAGS_TABLE]
    virtual = frames[VIRTUAL_TABLE]
    return {
        "tables": {table: int(len(df)) for table, df in frames.items()},
        "flag_rows_by_mode_alarm": {
            f"{mode}|{'alarm' if alarm else 'soft'}": int(n)
            for (mode, alarm), n in flags.groupby(["mode", "is_alarm"]).size().items()
        },
        "virtual_alarm_hours": {
            "causal": int(virtual["alarm_causal"].sum()),
            "offline": int(virtual["alarm_offline"].sum()),
        },
        "stations": int(virtual["station_key"].nunique()),
    }

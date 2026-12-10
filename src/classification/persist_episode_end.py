"""Load the H3b episode-end predictions into ``staging.episode_end_v3_raw`` (TRUNCATE + COPY).

Grain: station_key × event_time_local (hour t), test split only. Two kinds of rows:

* ``in_episode = true``: t is inside an episode that has lasted ≥ 3 hours at t. Carries
  the main model's P(ended within h), median / interval, the KM median, the main reason
  and, when the end was observed inside the test split, the actual remaining hours.
* ``in_episode = false``: PM2.5 ≥ 115 at t but the run is only 1–2 hours old, so it is not
  an episode yet. Model columns are NULL.

Hours below 115 or without a value are not in the table. Source:
artifacts/classification_v3/episode_end/predictions.parquet (scripts/run_episode_end.py).
Nothing here changes a number produced by the modelling script.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

import pandas as pd

from src.classification.episode_end import HORIZONS
from src.staging.load import connect

ROOT = Path(__file__).resolve().parents[2]
PRED_PATH = ROOT / "artifacts" / "classification_v3" / "episode_end" / "predictions.parquet"
RAW_TABLE = "staging.episode_end_v3_raw"

COLUMNS: tuple[str, ...] = (
    "station_key",
    "event_time_local",
    "split",
    "model_version",
    "main_model",
    "in_episode",
    "hours_so_far",
    "pm25_used",
    "pm25_observed",
    "substituted",
    "episode_id",
    "episode_start",
    "city_episode_id",
    *(f"p_end_{h}h" for h in HORIZONS),
    "pred_median_h",
    "pred_lo_h",
    "pred_hi_h",
    "pred_median_beyond",
    "pred_hi_beyond",
    "pred_mean_h",
    "km_median_h",
    "km_median_beyond",
    "reason_group",
    "reason_group_vi",
    "reason_vi",
    "reason_contribution_h",
    "end_observed",
    "actual_remaining_h",
    "known_ongoing_h",
    "censor_reason",
)

_P_COLS = ",\n    ".join(f"p_end_{h}h double precision" for h in HORIZONS)
DDL = f"""
create table {RAW_TABLE} (
    station_key integer not null,
    event_time_local timestamp not null,
    split text not null,
    model_version text not null,
    main_model text not null,
    in_episode boolean not null,
    hours_so_far integer not null,
    pm25_used double precision not null,
    pm25_observed double precision,
    substituted boolean not null,
    episode_id text,
    episode_start timestamp,
    city_episode_id text,
    {_P_COLS},
    pred_median_h integer,
    pred_lo_h integer,
    pred_hi_h integer,
    pred_median_beyond boolean,
    pred_hi_beyond boolean,
    pred_mean_h double precision,
    km_median_h integer,
    km_median_beyond boolean,
    reason_group text,
    reason_group_vi text,
    reason_vi text,
    reason_contribution_h double precision,
    end_observed boolean,
    actual_remaining_h integer,
    known_ongoing_h integer,
    censor_reason text,
    primary key (station_key, event_time_local)
);
"""

INT_COLS = ("hours_so_far", "pred_median_h", "pred_lo_h", "pred_hi_h", "km_median_h", "actual_remaining_h", "known_ongoing_h")
BOOL_COLS = ("in_episode", "substituted", "pred_median_beyond", "pred_hi_beyond", "km_median_beyond", "end_observed")


def build_frame(pred: pd.DataFrame) -> pd.DataFrame:
    """predictions.parquet → staging columns (test split only)."""
    df = pred.loc[pred["split"] == "test"].copy()
    df["pm25_used"] = df["pm25_ug_m3"].astype(float)
    ep = df["in_episode"].astype(bool)
    df["end_observed"] = pd.Series(pd.NA, index=df.index, dtype="boolean")
    df.loc[ep, "end_observed"] = df.loc[ep, "event"].astype(int) == 1
    df["actual_remaining_h"] = df["remaining_h"]
    # Hours after t known to be still ≥ 115 when the end was not observed.
    df["known_ongoing_h"] = df["time_h"].where(ep & (df["event"] != 1))
    for c in INT_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce").round().astype("Int64")
    for c in BOOL_COLS:
        df[c] = df[c].astype("boolean")
    df["event_time_local"] = pd.to_datetime(df["event_time_local"])
    df["episode_start"] = pd.to_datetime(df["episode_start"])
    df = df.loc[:, list(COLUMNS)].sort_values(["station_key", "event_time_local"]).reset_index(drop=True)
    if df.duplicated(["station_key", "event_time_local"]).any():
        raise ValueError("duplicate station_key × event_time_local")
    return df


def load_frame(path: Path = PRED_PATH) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"{path} — run scripts/run_episode_end.py --stage evaluate")
    return build_frame(pd.read_parquet(path))


def summarize(df: pd.DataFrame) -> dict[str, Any]:
    ep = df["in_episode"].astype(bool)
    return {
        "table": RAW_TABLE,
        "rows": int(len(df)),
        "rows_in_episode": int(ep.sum()),
        "rows_run_too_short": int((~ep).sum()),
        "episodes": int(df.loc[ep, "episode_id"].nunique()),
        "rows_end_observed": int(df["end_observed"].fillna(False).sum()),
        "first_hour": str(df["event_time_local"].min()),
        "last_hour": str(df["event_time_local"].max()),
    }


def _ensure_table(cur) -> None:
    schema, name = RAW_TABLE.split(".")
    cur.execute("create schema if not exists " + schema)
    cur.execute(
        "select column_name from information_schema.columns where table_schema = %s and table_name = %s "
        "order by ordinal_position",
        (schema, name),
    )
    existing = tuple(r[0] for r in cur.fetchall())
    if existing == COLUMNS:
        return
    if existing:
        cur.execute(f"drop table {RAW_TABLE}")
    cur.execute(DDL)


def load_episode_end_to_staging(conn=None) -> dict[str, Any]:
    df = load_frame()
    owned = conn is None
    if owned:
        conn = connect()
    try:
        with conn.cursor() as cur:
            _ensure_table(cur)
            cur.execute(f"truncate table {RAW_TABLE}")
            buf = io.StringIO()
            df.to_csv(buf, index=False, header=False, na_rep="", quoting=csv.QUOTE_MINIMAL)
            buf.seek(0)
            cur.copy_expert(f"COPY {RAW_TABLE} ({', '.join(COLUMNS)}) FROM STDIN WITH (FORMAT csv, NULL '')", buf)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if owned:
            conn.close()
    return summarize(df)

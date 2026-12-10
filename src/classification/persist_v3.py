"""Load the v3 alert predictions (H2 flip, H3 +3 … +24 h) and H3 explanations into staging.

Two raw tables, rebuilt with TRUNCATE + COPY on every load (same style as persist.py):

``staging.pm25_alert_v3_predictions_raw``
    One shared schema for every model. Grain: station_key × event_time_local (origin t)
    × horizon_h × model_version.

    - ``v1_locked``   h = 1, the published locked HistGB (``pred_old`` / ``proba_old`` in the
      flip parquet), on the same purged rows as v3_flip so the page can switch old/new on
      one timeline.
    - ``v3_flip``     h = 1, persistence + learned switch (H2).
    - ``v3_horizons`` h = 3, 6, …, 24 (every 3 h), four-level model (H3), val + test.
      ``pred_level`` / ``p_level_*`` are the strip variant the web shows (raw or smoothed,
      chosen on validation and recorded in model_lock.json ``strip.display_variant``);
      ``pred_level_raw`` is always the raw per-horizon model, the one the explanations
      describe. ``pred_alert`` / ``p_alert`` stay the raw binary alert.

    ``p_alert`` is always P(PM2.5(t+h) ≥ 115). The flip model outputs P(state changes), so
    for v3_flip ``p_alert = p_switch`` when ``s_t = 0`` and ``1 − p_switch`` when ``s_t = 1``;
    ``p_switch`` is kept beside it. ``pred_alert`` is copied from the artifacts, never
    re-derived. For v3_horizons it is the binary decision ``p(Đỏ) ≥ alert_cut`` and can
    disagree with ``pred_level = 3``.

    ``alert_cut`` is the p_alert value where the decision flips (display only). For v3_flip
    with s_t = 1 the rule is "no alert when P(switch down) ≥ τ_down", i.e. alert when
    p_alert > 1 − τ_down.

    ``persistence_cut`` is the PM2.5(t) cut of the persistence baseline for the binary alert,
    chosen on validation by the modelling step (e.g. 115 at 1 h; see model_lock.json). The mart
    derives the persistence columns from ``pm25_ug_m3`` and this cut.

``staging.pm25_alert_v3_explanations_raw``
    ``explanations_test/h??.parquet`` as is: one row per test hour predicted Cam/Đỏ (raw
    model) × group.

Nothing here changes a number produced by the modelling scripts.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.classification.constants import ALERT_THRESHOLD
from src.staging.load import connect

ROOT = Path(__file__).resolve().parents[2]
FLIP_DIR = ROOT / "artifacts" / "classification_v3" / "flip"
HORIZON_DIR = ROOT / "artifacts" / "classification_v3" / "horizons"
FLIP_PRED_PATH = FLIP_DIR / "predictions_v3_flip.parquet"
FLIP_META_PATH = ROOT / "models" / "pm25_alert_v3_flip" / "metadata.json"
FLIP_SELECTION_PATH = FLIP_DIR / "val_selection.json"
# One parquet per horizon (h03.parquet … h24.parquet) keeps every file under 20 MB.
HORIZON_PRED_DIR = HORIZON_DIR / "predictions"
HORIZON_LOCK_PATH = HORIZON_DIR / "model_lock.json"
EXPLAIN_DIR = HORIZON_DIR / "explanations_test"
# Read-only: the published t+1 predictions carry PM2.5(t+1) and the locked cut-off.
OLD_PRED_PATH = ROOT / "artifacts" / "classification" / "predictions.parquet"
OLD_META_PATH = ROOT / "models" / "pm25_alert" / "metadata.json"

RAW_TABLE = "staging.pm25_alert_v3_predictions_raw"
EXPLAIN_TABLE = "staging.pm25_alert_v3_explanations_raw"

MODEL_V1 = "v1_locked"
MODEL_FLIP = "v3_flip"
MODEL_HORIZONS = "v3_horizons"
MODEL_VERSIONS = (MODEL_V1, MODEL_FLIP, MODEL_HORIZONS)
HORIZONS_BY_MODEL = {MODEL_V1: (1,), MODEL_FLIP: (1,), MODEL_HORIZONS: (3, 6, 9, 12, 15, 18, 21, 24)}
STRIP_VARIANTS = ("raw", "smoothed")

LEVEL_EDGES = (35.0, 75.0, float(ALERT_THRESHOLD))  # Xanh | Vàng | Cam | Đỏ
LEVEL_NAMES_VI = ("Xanh", "Vàng", "Cam", "Đỏ")
N_LEVELS = len(LEVEL_NAMES_VI)

# Flip bundle family codes → the family names used by the horizon models.
FAMILY_NAMES = {
    "histgb": "hist_gradient_boosting",
    "logreg": "logistic_regression",
    "tree": "decision_tree",
}

GRAIN = ("station_key", "event_time_local", "horizon_h", "model_version")

PREDICTION_COLUMNS = (
    "station_key",
    "event_time_local",
    "target_time_local",
    "split",
    "horizon_h",
    "model_version",
    "model_family",
    "pm25_ug_m3",
    "y_pm25_target",
    "y_alert",
    "pred_alert",
    "p_alert",
    "alert_cut",
    "y_level",
    "pred_level",
    "p_level_0",
    "p_level_1",
    "p_level_2",
    "p_level_3",
    "s_t",
    "p_switch",
    "persistence_cut",
    "pred_level_raw",
)

# Columns that are NULL by design on some rows (nullable integers use pandas Int64).
NULLABLE_INT_COLUMNS = ("y_level", "pred_level", "s_t", "pred_level_raw")
NULLABLE_FLOAT_COLUMNS = ("y_pm25_target", "p_level_0", "p_level_1", "p_level_2", "p_level_3", "p_switch")

PREDICTION_DDL = f"""
create table {RAW_TABLE} (
    station_key integer not null,
    event_time_local timestamp not null,
    target_time_local timestamp not null,
    split text not null,
    horizon_h smallint not null,
    model_version text not null,
    model_family text not null,
    pm25_ug_m3 double precision not null,
    y_pm25_target double precision,
    y_alert smallint not null,
    pred_alert smallint not null,
    p_alert double precision not null,
    alert_cut double precision not null,
    y_level smallint,
    pred_level smallint,
    p_level_0 double precision,
    p_level_1 double precision,
    p_level_2 double precision,
    p_level_3 double precision,
    s_t smallint,
    p_switch double precision,
    persistence_cut double precision not null,
    pred_level_raw smallint,
    primary key (station_key, event_time_local, horizon_h, model_version)
);
"""

EXPLAIN_COLUMNS = (
    "station_key",
    "station_name",
    "event_time_local",
    "target_time_local",
    "horizon_h",
    "model_version",
    "pred_level",
    "pred_level_vi",
    "p_red",
    "p_ge_cam",
    "target",
    "p_target",
    "group_code",
    "group_vi",
    "group_rank",
    "contribution_pp",
    "p_target_if_typical",
    "contribution_red_pp",
    "contribution_ge_cam_pp",
    "sentence_vi",
    "summary_vi",
)

EXPLAIN_DDL = f"""
create table {EXPLAIN_TABLE} (
    station_key integer not null,
    station_name text not null,
    event_time_local timestamp not null,
    target_time_local timestamp not null,
    horizon_h smallint not null,
    model_version text not null,
    pred_level smallint not null,
    pred_level_vi text not null,
    p_red double precision not null,
    p_ge_cam double precision not null,
    target text not null,
    p_target double precision not null,
    group_code text not null,
    group_vi text not null,
    group_rank smallint not null,
    contribution_pp double precision not null,
    p_target_if_typical double precision not null,
    contribution_red_pp double precision not null,
    contribution_ge_cam_pp double precision not null,
    sentence_vi text not null,
    summary_vi text not null,
    primary key (station_key, event_time_local, horizon_h, group_code)
);
"""


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------
def pm25_level(values) -> np.ndarray:
    """0 Xanh (<35), 1 Vàng (35–<75), 2 Cam (75–<115), 3 Đỏ (≥115); NaN → -1.

    Same cut-offs and closed side as ``multi_horizon.pm25_level`` (kept local so this
    loader does not import the modelling stack).
    """
    arr = np.asarray(values, dtype=float)
    out = np.digitize(arr, LEVEL_EDGES, right=False).astype(int)
    out[~np.isfinite(arr)] = -1
    return out


def p_alert_from_switch(p_switch, s_t) -> np.ndarray:
    """P(PM2.5(t+1) ≥ 115) from the flip model's P(state changes) and the current state.

    Below the threshold (s_t = 0) a switch means an alert: p_alert = p_switch.
    At or above it (s_t = 1) a switch means the alert ends: p_alert = 1 − p_switch.
    """
    p = np.asarray(p_switch, dtype=float)
    s = np.asarray(s_t, dtype=int)
    if p.shape != s.shape:
        raise ValueError("p_switch and s_t must have the same shape")
    if not np.isin(s, (0, 1)).all():
        raise ValueError("s_t must be 0 or 1")
    return np.where(s == 0, p, 1.0 - p)


def flip_decision(p_switch, s_t, tau_up: float, tau_down: float) -> np.ndarray:
    """The flip rule: stay at s_t unless that side's P(switch) reaches its τ."""
    p = np.asarray(p_switch, dtype=float)
    s = np.asarray(s_t, dtype=int)
    switch = np.where(s == 0, p >= tau_up, p >= tau_down)
    return np.where(switch, 1 - s, s).astype(int)


def flip_alert_cut(s_t, tau_up: float, tau_down: float) -> np.ndarray:
    """p_alert value where the flip decision changes (display only)."""
    s = np.asarray(s_t, dtype=int)
    return np.where(s == 0, float(tau_up), 1.0 - float(tau_down))


def _empty_levels(n: int) -> dict[str, Any]:
    return {
        "pred_level": pd.array([pd.NA] * n, dtype="Int64"),
        **{f"p_level_{k}": np.full(n, np.nan) for k in range(N_LEVELS)},
    }


def _finish(df: pd.DataFrame) -> pd.DataFrame:
    """Column order and dtypes of PREDICTION_COLUMNS (nullable ints stay Int64 for COPY)."""
    out = df.loc[:, list(PREDICTION_COLUMNS)].copy()
    out["station_key"] = out["station_key"].astype(int)
    out["horizon_h"] = out["horizon_h"].astype(int)
    for col in ("y_alert", "pred_alert"):
        out[col] = out[col].astype(int)
    for col in NULLABLE_INT_COLUMNS:
        out[col] = out[col].astype("Int64")
    for col in ("pm25_ug_m3", "p_alert", "alert_cut", "persistence_cut", *NULLABLE_FLOAT_COLUMNS):
        out[col] = out[col].astype(float)
    out["event_time_local"] = pd.to_datetime(out["event_time_local"])
    out["target_time_local"] = pd.to_datetime(out["target_time_local"])
    out["split"] = out["split"].astype(str)
    out["model_version"] = out["model_version"].astype(str)
    out["model_family"] = out["model_family"].astype(str)
    return out.reset_index(drop=True)


def build_one_hour_frames(
    flip: pd.DataFrame,
    targets: pd.DataFrame | None,
    *,
    tau_up: float,
    tau_down: float,
    flip_family: str,
    v1_cutoff: float,
    v1_family: str = "hist_gradient_boosting",
    persistence_cut: float = float(ALERT_THRESHOLD),
) -> pd.DataFrame:
    """v1_locked + v3_flip rows (h = 1) from the flip parquet.

    ``targets`` supplies PM2.5(t+1) (``y_pm25_target``) keyed on station × origin; rows
    without a match keep NULL.
    """
    required = {"station_key", "event_time_local", "target_time_local", "split", "pm25_ug_m3",
                "s_t", "y_alert", "pred", "p_switch", "pred_old", "proba_old"}
    missing = required - set(flip.columns)
    if missing:
        raise ValueError(f"flip predictions miss columns: {sorted(missing)}")
    df = flip.copy()
    df["station_key"] = df["station_key"].astype(int)
    df["event_time_local"] = pd.to_datetime(df["event_time_local"])
    if "horizon_h" in df and not df["horizon_h"].eq(1).all():
        raise ValueError("flip predictions must all have horizon_h = 1")

    s_t = df["s_t"].astype(int).to_numpy()
    expected_state = (df["pm25_ug_m3"].to_numpy(dtype=float) >= float(ALERT_THRESHOLD)).astype(int)
    if not np.array_equal(s_t, expected_state):
        raise ValueError("s_t does not equal 1[PM2.5(t) ≥ 115]")
    if not np.array_equal(flip_decision(df["p_switch"], s_t, tau_up, tau_down), df["pred"].astype(int).to_numpy()):
        raise ValueError("pred does not follow the τ rule of the flip bundle (τ_up / τ_down mismatch)")

    if targets is not None and len(targets):
        t = targets.loc[:, ["station_key", "event_time_local", "y_pm25_target"]].copy()
        t["station_key"] = t["station_key"].astype(int)
        t["event_time_local"] = pd.to_datetime(t["event_time_local"])
        t = t.drop_duplicates(["station_key", "event_time_local"], keep="last")
        df = df.merge(t, on=["station_key", "event_time_local"], how="left", validate="1:1")
    else:
        df["y_pm25_target"] = np.nan

    level = pm25_level(df["y_pm25_target"])
    y_level = pd.array(np.where(level >= 0, level, 0), dtype="Int64")
    y_level[level < 0] = pd.NA
    n = len(df)
    common = {
        "station_key": df["station_key"],
        "event_time_local": df["event_time_local"],
        "target_time_local": df["target_time_local"],
        "split": df["split"],
        "horizon_h": 1,
        "pm25_ug_m3": df["pm25_ug_m3"],
        "y_pm25_target": df["y_pm25_target"],
        "y_alert": df["y_alert"],
        "y_level": y_level,
        "s_t": s_t,
        "persistence_cut": float(persistence_cut),
        "pred_level_raw": pd.array([pd.NA] * n, dtype="Int64"),
        **_empty_levels(n),
    }
    v1 = pd.DataFrame(
        {
            **common,
            "model_version": MODEL_V1,
            "model_family": v1_family,
            "pred_alert": df["pred_old"],
            "p_alert": df["proba_old"],
            "alert_cut": float(v1_cutoff),
            "p_switch": np.nan,
        }
    )
    new = pd.DataFrame(
        {
            **common,
            "model_version": MODEL_FLIP,
            "model_family": flip_family,
            "pred_alert": df["pred"],
            "p_alert": p_alert_from_switch(df["p_switch"], s_t),
            "alert_cut": flip_alert_cut(s_t, tau_up, tau_down),
            "p_switch": df["p_switch"],
        }
    )
    return _finish(pd.concat([v1, new], ignore_index=True))


def build_horizon_frame(
    horizons: pd.DataFrame,
    *,
    model_family: dict[int, str],
    alert_cut: dict[int, float],
    persistence_cut: dict[int, float],
    display: str = "raw",
) -> pd.DataFrame:
    """v3_horizons rows (h = 3 … 24) from the H3 parquets; p_alert = p(Đỏ) of the raw model.

    ``display`` = "smoothed" puts the smoothed strip (``pred_level_smooth``, ``ps_level_*``)
    into ``pred_level`` / ``p_level_*``; the raw level is kept in ``pred_level_raw``.
    """
    if display not in STRIP_VARIANTS:
        raise ValueError(f"display must be one of {STRIP_VARIANTS}, got {display!r}")
    df = horizons.copy()
    df["horizon_h"] = df["horizon_h"].astype(int)
    unknown = sorted(set(df["horizon_h"]) - set(model_family))
    if unknown:
        raise ValueError(f"no model family / cuts for horizons {unknown}")
    h = df["horizon_h"]
    smoothed = display == "smoothed"
    prob = "ps" if smoothed else "p"
    out = pd.DataFrame(
        {
            "station_key": df["station_key"],
            "event_time_local": df["event_time_local"],
            "target_time_local": df["target_time_local"],
            "split": df["split"],
            "horizon_h": h,
            "model_version": MODEL_HORIZONS,
            "model_family": h.map(model_family),
            "pm25_ug_m3": df["pm25_ug_m3"],
            "y_pm25_target": df["y_pm25_target"],
            "y_alert": df["y_alert"],
            "pred_alert": df["pred_alert"],
            "p_alert": df["p_red"].astype(float),
            "alert_cut": h.map(alert_cut).astype(float),
            "y_level": df["y_level"],
            "pred_level": df["pred_level_smooth"] if smoothed else df["pred_level"],
            **{f"p_level_{k}": df[f"{prob}_level_{k}"].astype(float) for k in range(N_LEVELS)},
            "s_t": pd.array([pd.NA] * len(df), dtype="Int64"),
            "p_switch": np.nan,
            "persistence_cut": h.map(persistence_cut).astype(float),
            "pred_level_raw": df["pred_level"],
        }
    )
    return _finish(out)


def build_explanation_frame(expl: pd.DataFrame) -> pd.DataFrame:
    df = expl.rename(columns={"rank": "group_rank"}).copy()
    missing = set(EXPLAIN_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"explanations miss columns: {sorted(missing)}")
    df = df.loc[:, list(EXPLAIN_COLUMNS)]
    for col in ("station_key", "horizon_h", "pred_level", "group_rank"):
        df[col] = df[col].astype(int)
    for col in ("event_time_local", "target_time_local"):
        df[col] = pd.to_datetime(df[col])
    return df.reset_index(drop=True)


def check_grain(df: pd.DataFrame, keys=GRAIN) -> None:
    dup = int(df.duplicated(list(keys)).sum())
    if dup:
        raise ValueError(f"{dup} duplicate rows on grain {keys}")


# ---------------------------------------------------------------------------
# Artifact readers
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def flip_settings() -> dict[str, Any]:
    meta = _read_json(FLIP_META_PATH)
    level_cut = float(ALERT_THRESHOLD)
    if FLIP_SELECTION_PATH.is_file():
        level_cut = float(_read_json(FLIP_SELECTION_PATH).get("level_rule", {}).get("cut", level_cut))
    old_cutoff = 0.5
    if OLD_META_PATH.is_file():
        old_cutoff = float(_read_json(OLD_META_PATH).get("probability_cutoff", old_cutoff))
    return {
        "tau_up": float(meta["tau_up"]),
        "tau_down": float(meta["tau_down"]),
        "flip_family": FAMILY_NAMES.get(meta.get("family", ""), str(meta.get("family", "unknown"))),
        "v1_cutoff": old_cutoff,
        "persistence_cut": level_cut,
    }


def horizon_settings() -> dict[str, Any]:
    lock = _read_json(HORIZON_LOCK_PATH)
    family: dict[int, str] = {}
    cut: dict[int, float] = {}
    pers: dict[int, float] = {}
    for sel in lock["selections"]:
        if sel.get("mode") != "causal":
            continue
        h = int(sel["horizon_h"])
        family[h] = str(sel["chosen_model"])
        cut[h] = float(sel["alert_cut"])
        pers[h] = float(sel["baseline_alert_cuts"]["persistence"])
    display = str(lock.get("strip", {}).get("display_variant", "raw"))
    return {"model_family": family, "alert_cut": cut, "persistence_cut": pers, "display": display}


def _read_horizon_parquets(folder: Path) -> pd.DataFrame:
    files = sorted(folder.glob("h*.parquet"))
    if not files:
        raise FileNotFoundError(f"No h*.parquet in {folder.relative_to(ROOT)} — run run_classification_v3.py")
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def load_prediction_frame() -> pd.DataFrame:
    for path in (FLIP_PRED_PATH, FLIP_META_PATH, HORIZON_LOCK_PATH):
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path.relative_to(ROOT)} — run the H2/H3 scripts first")
    flip = pd.read_parquet(FLIP_PRED_PATH)
    targets = (
        pd.read_parquet(OLD_PRED_PATH, columns=["station_key", "event_time_local", "y_pm25_target"])
        if OLD_PRED_PATH.is_file()
        else None
    )
    one_hour = build_one_hour_frames(flip, targets, **flip_settings())
    multi = build_horizon_frame(_read_horizon_parquets(HORIZON_PRED_DIR), **horizon_settings())
    df = pd.concat([one_hour, multi], ignore_index=True)
    check_grain(df)
    return df


def load_explanation_frame() -> pd.DataFrame:
    df = build_explanation_frame(_read_horizon_parquets(EXPLAIN_DIR))
    check_grain(df, ("station_key", "event_time_local", "horizon_h", "group_code"))
    return df


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def _ensure_table(cur, table: str, ddl: str, columns: tuple[str, ...]) -> None:
    """Create the raw table; recreate it when its columns differ (these tables are ours)."""
    schema, name = table.split(".")
    cur.execute("create schema if not exists " + schema)
    cur.execute(
        """
        select column_name from information_schema.columns
        where table_schema = %s and table_name = %s
        order by ordinal_position
        """,
        (schema, name),
    )
    existing = tuple(r[0] for r in cur.fetchall())
    if existing == columns:
        return
    if existing:
        cur.execute(f"drop table {table}")
    cur.execute(ddl)


def _copy(cur, table: str, df: pd.DataFrame, columns: tuple[str, ...]) -> None:
    cur.execute(f"truncate table {table}")
    buf = io.StringIO()
    df.loc[:, list(columns)].to_csv(buf, index=False, header=False, na_rep="", quoting=csv.QUOTE_MINIMAL)
    buf.seek(0)
    cur.copy_expert(
        f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv, NULL '')",
        buf,
    )


def summarize(pred: pd.DataFrame, expl: pd.DataFrame) -> dict[str, Any]:
    counts = (
        pred.groupby(["model_version", "horizon_h", "split"]).size().rename("rows").reset_index()
    )
    return {
        "table": RAW_TABLE,
        "row_count": int(len(pred)),
        "rows_by_model": [
            {"model_version": r.model_version, "horizon_h": int(r.horizon_h), "split": r.split, "rows": int(r.rows)}
            for r in counts.itertuples()
        ],
        "stations": int(pred["station_key"].nunique()),
        "explanations_table": EXPLAIN_TABLE,
        "explanation_rows": int(len(expl)),
        "explained_hours": int(len(expl.drop_duplicates(["station_key", "event_time_local", "horizon_h"]))),
    }


def load_alerts_v3_to_staging(conn=None) -> dict[str, Any]:
    """TRUNCATE + COPY both raw tables in one transaction."""
    pred = load_prediction_frame()
    expl = load_explanation_frame()
    owned = conn is None
    if owned:
        conn = connect()
    try:
        with conn.cursor() as cur:
            _ensure_table(cur, RAW_TABLE, PREDICTION_DDL, PREDICTION_COLUMNS)
            _ensure_table(cur, EXPLAIN_TABLE, EXPLAIN_DDL, EXPLAIN_COLUMNS)
            _copy(cur, RAW_TABLE, pred, PREDICTION_COLUMNS)
            _copy(cur, EXPLAIN_TABLE, expl, EXPLAIN_COLUMNS)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if owned:
            conn.close()
    return summarize(pred, expl)

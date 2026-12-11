"""Guardian step B: how much does a flagged hour matter to the t+1 alert?

For every causal alarm hour of H1 (2013-2016, ``flags.parquet``) the old locked
t+1 model is scored twice at that origin:
  raw          the stored matrix row (the reading as published)
  substituted  every PM2.5 feature rebuilt from ``pm25_used`` (each causal
               alarm hour replaced by the virtual station), exactly as
               ``pipeline.case_with_substituted_model`` does.
The level of the hour follows a fixed rule, written before any count was
computed and not tuned on anything:
  Nghiêm trọng  the 0.5 alert decision flips between raw and substituted
  Đáng chú ý    |p_sub - p_raw| >= 0.2
  Theo dõi      everything else (also hours without a matrix row)

H1's frozen thresholds are only read, never changed.
"""

from __future__ import annotations

from typing import Iterable

import numpy as np
import pandas as pd

from src.quality import constants as C

GUARDIAN_OUT = C.OUT / "guardian"
SEVERITY_PARQUET = GUARDIAN_OUT / "severity.parquet"
SEVERITY_COUNTS = GUARDIAN_OUT / "severity_counts.csv"
VIRTUAL_SERIES = C.OUT / "virtual_series.parquet"
FLAGS = C.OUT / "flags.parquet"

# Fixed by the brief (not tuned): the old model's own cut-off, and the |Δp| line.
DECISION_CUTOFF = 0.5
NOTABLE_DELTA = 0.2

CRITICAL = "Nghiêm trọng"
NOTABLE = "Đáng chú ý"
WATCH = "Theo dõi"
LEVELS: tuple[str, ...] = (CRITICAL, NOTABLE, WATCH)
LEVEL_RANK = {CRITICAL: 3, NOTABLE: 2, WATCH: 1}

DETECTOR_VI = {
    "SPIKE_DROP": "Tụt bất thường",
    "SPIKE_UP": "Nhảy bất thường",
    "STUCK": "Đứng số",
    "DRIFT": "Lệch dần",
}

# The brief asks for 2013-2016; the UCI panel runs to 2017-02 and the matrix ends 2016-12-31.
PERIOD_END = "2016-12-31 23:00:00"

CASE_STATION = "Wanshouxigong"
CASE_HOUR = pd.Timestamp("2016-12-20 15:00:00")


def classify(p_raw, p_sub, *, cutoff: float = DECISION_CUTOFF, notable: float = NOTABLE_DELTA) -> np.ndarray:
    """Level per hour from the two probabilities. NaN probabilities give WATCH."""
    p_raw = np.asarray(p_raw, dtype=float)
    p_sub = np.asarray(p_sub, dtype=float)
    ok = np.isfinite(p_raw) & np.isfinite(p_sub)
    flips = ok & ((p_raw >= cutoff) != (p_sub >= cutoff))
    big = ok & (np.abs(np.where(ok, p_sub - p_raw, 0.0)) >= notable)
    return np.where(flips, CRITICAL, np.where(big, NOTABLE, WATCH)).astype(object)


def max_level(levels: Iterable[str]) -> str:
    best = WATCH
    for lv in levels:
        if LEVEL_RANK.get(lv, 0) > LEVEL_RANK[best]:
            best = lv
    return best


def alarm_hours(flags: pd.DataFrame, mode: str = "causal") -> pd.DataFrame:
    """One row per flagged station-hour: detectors joined with '+', episode id, values."""
    f = flags[(flags["mode"] == mode) & flags["is_alarm"].astype(bool)].copy()
    f["event_time_local"] = pd.to_datetime(f["event_time_local"])
    order = {code: i for i, code in enumerate(C.ALARM_CODES)}
    f["_o"] = f["detector"].map(order)
    f = f.sort_values(["station_key", "event_time_local", "_o"])
    g = f.groupby(["station_key", "event_time_local"], sort=True)
    out = g.agg(
        station_name=("station_name", "first"),
        detectors=("detector", lambda s: "+".join(s)),
        observed_pm25=("observed_pm25", "first"),
        virtual_pm25=("virtual_pm25", "first"),
        z=("z", "first"),
        alarm_episode_id=("alarm_episode_id", "first"),
    ).reset_index()
    out["station_key"] = out["station_key"].astype(int)
    return out


def others_range(vser: pd.DataFrame, hours: pd.DataFrame) -> pd.DataFrame:
    """min / max of the other 11 stations' observed PM2.5 at each (station, hour) of ``hours``."""
    wide = vser.pivot(index="event_time_local", columns="station_key", values="observed_pm25")
    t_idx = wide.index.get_indexer(pd.to_datetime(hours["event_time_local"]))
    cols = list(wide.columns)
    arr = wide.to_numpy(dtype=float)
    mins = np.full(len(hours), np.nan)
    maxs = np.full(len(hours), np.nan)
    for i, (ti, key) in enumerate(zip(t_idx, hours["station_key"].astype(int))):
        if ti < 0:
            continue
        row = np.delete(arr[ti], cols.index(key))
        if np.isfinite(row).any():
            mins[i], maxs[i] = np.nanmin(row), np.nanmax(row)
    return pd.DataFrame({"others_min_pm25": mins, "others_max_pm25": maxs}, index=hours.index)


def model_columns(bundle: dict) -> list[str]:
    cols = ["station_key", "event_time_local", "split", *bundle["feature_cols"]]
    return list(dict.fromkeys(cols))


def score_origins(
    hours: pd.DataFrame,
    matrix: pd.DataFrame,
    panel_used: pd.DataFrame,
    bundle: dict,
    *,
    raw_panel: pd.DataFrame | None = None,
    value_col: str = "pm25_used",
) -> pd.DataFrame:
    """p_raw / p_sub of the old model at each (station, hour) origin of ``hours``.

    ``raw_panel`` (with ``pm25``) rebuilds the raw features too; without it the
    stored matrix row is the raw input. Rows without a matrix origin get NaN.
    """
    from src.quality.evaluate import predict_old
    from src.quality.panel import recompute_pm25_features

    keys = hours.loc[:, ["station_key", "event_time_local"]].copy()
    keys["station_key"] = keys["station_key"].astype(int)
    m = matrix.copy()
    m["station_key"] = m["station_key"].astype(int)
    m["event_time_local"] = pd.to_datetime(m["event_time_local"])
    rows = keys.merge(m, on=["station_key", "event_time_local"], how="inner")
    out = keys.copy()
    out["has_model_row"] = False
    out["split"] = None
    out["p_raw"] = np.nan
    out["p_sub"] = np.nan
    if rows.empty:
        return out
    raw_rows = recompute_pm25_features(rows, raw_panel, value_col="pm25") if raw_panel is not None else rows
    _, p_raw = predict_old(bundle, raw_rows)
    sub_rows = recompute_pm25_features(rows, panel_used, value_col=value_col)
    _, p_sub = predict_old(bundle, sub_rows)
    scored = pd.DataFrame({
        "station_key": rows["station_key"].to_numpy(),
        "event_time_local": rows["event_time_local"].to_numpy(),
        "split_m": rows["split"].to_numpy(),
        "p_raw_m": p_raw,
        "p_sub_m": p_sub,
    })
    out = out.merge(scored, on=["station_key", "event_time_local"], how="left")
    hit = out["p_raw_m"].notna()
    out.loc[hit, "has_model_row"] = True
    out["split"] = out["split_m"]
    out["p_raw"] = out["p_raw_m"]
    out["p_sub"] = out["p_sub_m"]
    return out.drop(columns=["split_m", "p_raw_m", "p_sub_m"])


def add_levels(frame: pd.DataFrame, *, cutoff: float = DECISION_CUTOFF) -> pd.DataFrame:
    out = frame.copy()
    out["delta_p"] = out["p_sub"] - out["p_raw"]
    out["decision_raw"] = np.where(out["p_raw"].notna(), out["p_raw"] >= cutoff, pd.NA)
    out["decision_sub"] = np.where(out["p_sub"].notna(), out["p_sub"] >= cutoff, pd.NA)
    ok = out["p_raw"].notna() & out["p_sub"].notna()
    out["decision_flips"] = ok & ((out["p_raw"] >= cutoff) != (out["p_sub"] >= cutoff))
    out["severity"] = classify(out["p_raw"], out["p_sub"], cutoff=cutoff)
    out["severity_rank"] = out["severity"].map(LEVEL_RANK).astype(int)
    return out


def severity_counts(sev: pd.DataFrame) -> pd.DataFrame:
    """Long table: scope (all / year / station / station_year) x level -> hours."""
    s = sev.copy()
    s["year"] = pd.to_datetime(s["event_time_local"]).dt.year
    parts = []

    def block(scope: str, keys: list[str]) -> None:
        if keys:
            g = s.groupby([*keys, "severity"]).size().rename("hours").reset_index()
        else:
            g = s.groupby("severity").size().rename("hours").reset_index()
        g.insert(0, "scope", scope)
        parts.append(g)

    block("all", [])
    block("year", ["year"])
    block("station", ["station_name"])
    block("station_year", ["station_name", "year"])
    out = pd.concat(parts, ignore_index=True)
    out["severity_rank"] = out["severity"].map(LEVEL_RANK)
    cols = ["scope", "year", "station_name", "severity", "severity_rank", "hours"]
    for c in cols:
        if c not in out.columns:
            out[c] = pd.NA
    out = out.loc[:, cols]
    out["year"] = out["year"].astype("Int64")
    return out.sort_values(["scope", "station_name", "year", "severity_rank"], ascending=[True, True, True, False],
                           na_position="first").reset_index(drop=True)


def run_severity(log) -> dict:
    """Stage ``severity``: writes severity.parquet and severity_counts.csv."""
    from src.quality.evaluate import load_old_model

    GUARDIAN_OUT.mkdir(parents=True, exist_ok=True)
    flags = pd.read_parquet(FLAGS)
    hours = alarm_hours(flags, "causal")
    n_all = len(hours)
    hours = hours[hours["event_time_local"] <= pd.Timestamp(PERIOD_END)].reset_index(drop=True)
    log(f"causal alarm station-hours: {len(hours)} in 2013-2016 ({n_all - len(hours)} in 2017 left out)")
    vser = pd.read_parquet(VIRTUAL_SERIES, columns=["station_key", "event_time_local", "observed_pm25", "pm25_used"])
    vser["event_time_local"] = pd.to_datetime(vser["event_time_local"])
    vser["station_key"] = vser["station_key"].astype(int)
    hours = pd.concat([hours, others_range(vser, hours)], axis=1)
    bundle = load_old_model()
    matrix = pd.read_parquet(C.MATRIX, columns=model_columns(bundle))
    scored = score_origins(hours, matrix, vser.loc[:, ["station_key", "event_time_local", "pm25_used"]], bundle)
    del matrix
    sev = hours.merge(scored, on=["station_key", "event_time_local"], how="left")
    sev = add_levels(sev)
    used = vser.set_index(["station_key", "event_time_local"])["pm25_used"]
    sev["pm25_used"] = used.reindex(pd.MultiIndex.from_frame(sev[["station_key", "event_time_local"]])).to_numpy()
    sev["year"] = sev["event_time_local"].dt.year.astype(int)
    sev = sev.sort_values(["event_time_local", "station_key"]).reset_index(drop=True)
    for col in ("observed_pm25", "virtual_pm25", "z", "pm25_used", "others_min_pm25", "others_max_pm25"):
        sev[col] = sev[col].astype("float32")
    sev["decision_raw"] = sev["decision_raw"].astype("boolean")
    sev["decision_sub"] = sev["decision_sub"].astype("boolean")
    sev.to_parquet(SEVERITY_PARQUET, index=False)
    counts = severity_counts(sev)
    counts.to_csv(SEVERITY_COUNTS, index=False, encoding="utf-8")
    case = sev[(sev["station_name"] == CASE_STATION) & (sev["event_time_local"] == CASE_HOUR)]
    if len(case) != 1:
        raise RuntimeError("the 2016-12-20 15:00 Wanshouxigong hour is not among the causal alarm hours")
    c = case.iloc[0]
    if (round(float(c["p_raw"]), 3), round(float(c["p_sub"]), 3)) != (0.585, 0.979):
        raise RuntimeError(f"case check failed: {c['p_raw']:.6f} -> {c['p_sub']:.6f}, expected 0.585 -> 0.979")
    log(f"case check: {c['p_raw']:.3f} -> {c['p_sub']:.3f} ({c['severity']})")
    return {
        "period": f"2013-03-01 .. {PERIOD_END}",
        "alarm_station_hours": int(len(sev)),
        "alarm_station_hours_2017_left_out": int(n_all - len(sev)),
        "with_model_row": int(sev["has_model_row"].sum()),
        "without_model_row": int((~sev["has_model_row"]).sum()),
        "by_level": {lv: int((sev["severity"] == lv).sum()) for lv in LEVELS},
        "decision_flips": int(sev["decision_flips"].sum()),
        "flips_up": int((sev["decision_flips"] & (sev["p_sub"] >= DECISION_CUTOFF)).sum()),
        "flips_down": int((sev["decision_flips"] & (sev["p_sub"] < DECISION_CUTOFF)).sum()),
        "case_20161220_15h": {"p_raw": float(c["p_raw"]), "p_sub": float(c["p_sub"]), "severity": c["severity"]},
    }


__all__ = [
    "CRITICAL",
    "DECISION_CUTOFF",
    "LEVELS",
    "LEVEL_RANK",
    "NOTABLE",
    "NOTABLE_DELTA",
    "WATCH",
    "add_levels",
    "alarm_hours",
    "classify",
    "max_level",
    "others_range",
    "run_severity",
    "score_origins",
    "severity_counts",
]

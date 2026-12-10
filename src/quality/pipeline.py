"""Stages flag / inject / evaluate of scripts/run_quality_monitor.py."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

from src.classification.target import add_alert_target
from src.quality import constants as C
from src.quality.detectors import (
    ALARM_CODES,
    Thresholds,
    alarm_union,
    count_episodes,
    episode_ids,
    flags_long,
)
from src.quality.evaluate import (
    affected_rows,
    alert_scores,
    collateral_alarm_hours,
    episode_table,
    false_alarm_rate,
    flip_predictor,
    hourly_confusion,
    load_old_model,
    predict_old,
)
from src.quality.inject import apply_faults, corrupted_panel, noise_scale_by_station, plan_faults
from src.quality.monitor import Scored, detect, frozen_thresholds, load_virtual_station, score_panel, split_of
from src.quality.panel import load_hourly_panel, recompute_pm25_features, station_keys, substitute_flagged

REASONS = (
    ("SPIKE_DROP", "Tụt/nhảy bất thường",
     "Số đo thấp hơn hẳn mức trạm ảo ước lượng từ các trạm khác (z ≤ −k và lệch ≥ 20 µg/m³). "
     "Thường gặp khi máy đo có lúc hỏng hoặc mất mẫu trong một vài giờ.", True),
    ("SPIKE_UP", "Tụt/nhảy bất thường",
     "Số đo cao hơn hẳn mức trạm ảo ước lượng từ các trạm khác (z ≥ k và lệch ≥ 20 µg/m³). "
     "Có thể là nguồn bụi rất gần trạm hoặc máy đo có lúc hỏng.", True),
    ("STUCK", "Đứng số",
     "Số đo giữ gần như nguyên một giá trị (trong khoảng 1 µg/m³) từ L giờ trở lên, "
     "trong khi trung vị các trạm khác thay đổi ít nhất 20 µg/m³.", True),
    ("DRIFT", "Lệch dần",
     "Độ lệch so với trạm ảo cộng dồn theo thời gian (CUSUM hai phía) vượt ngưỡng: "
     "dấu hiệu máy đo trôi dần, cần hiệu chuẩn lại.", True),
    ("PM25_GT_PM10", "PM2.5 > PM10",
     "PM2.5 lớn hơn PM10 từ 10 µg/m³ trở lên tại cùng trạm, cùng giờ. Cờ mềm chỉ để hiển thị, "
     "không tính là báo động và không thay số.", False),
)

CASE_STATION = "Wanshouxigong"
CASE_DAY = "2016-12-20"


def _rows_between(times: pd.DatetimeIndex, start: str, end: str) -> np.ndarray:
    return np.asarray((times >= pd.Timestamp(start)) & (times <= pd.Timestamp(end)))


def load_matrix_alerts() -> pd.DataFrame:
    """Locked matrix + t+1 alert label + station_name (all splits)."""
    matrix = pd.read_parquet(C.MATRIX)
    matrix["event_time_local"] = pd.to_datetime(matrix["event_time_local"])
    df = add_alert_target(matrix, horizon=1)
    names = station_keys()
    df = df.merge(names, on="station_key", how="left")
    return df


def dim_alarm_reason() -> pd.DataFrame:
    return pd.DataFrame(REASONS, columns=["reason_code", "reason_name_vi", "reason_description_vi", "is_alarm"])


# ---------------------------------------------------------------------------
# flag stage (real data)
# ---------------------------------------------------------------------------


def virtual_series_frame(scored: Scored, masks: dict[str, dict[str, np.ndarray]], pm_used: np.ndarray) -> pd.DataFrame:
    a = scored.arrays
    T, S = a.pm.shape
    return pd.DataFrame(
        {
            "station_key": np.tile(np.asarray(a.station_keys, dtype=np.int16), T),
            "event_time_local": np.repeat(a.times.to_numpy(), S),
            "observed_pm25": a.pm.reshape(-1).astype(np.float32),
            "virtual_pm25": scored.virtual.reshape(-1).astype(np.float32),
            "z": scored.z.reshape(-1).astype(np.float32),
            "alarm_causal": alarm_union(masks["causal"]).reshape(-1),
            "alarm_offline": alarm_union(masks["offline"]).reshape(-1),
            "pm25_used": pm_used.reshape(-1).astype(np.float32),
        }
    ).sort_values(["station_key", "event_time_local"]).reset_index(drop=True)


def flags_summary(scored: Scored, masks: dict[str, dict[str, np.ndarray]]) -> pd.DataFrame:
    a = scored.arrays
    years = a.times.year.to_numpy()
    observed = np.isfinite(a.pm)
    rows = []
    unions = {mode: alarm_union(masks[mode]) for mode in masks}
    for j, (key, name) in enumerate(zip(a.station_keys, a.station_names)):
        for year in (2013, 2014, 2015, 2016):
            sel = years == year
            row: dict[str, Any] = {
                "station_key": key,
                "station_name": name,
                "year": year,
                "hours": int(sel.sum()),
                "observed_hours": int(observed[sel, j].sum()),
            }
            for mode in ("causal", "offline"):
                for code in (*ALARM_CODES, "PM25_GT_PM10"):
                    m = masks[mode][code][:, [j]]
                    row[f"{mode}_{code}_hours"] = int(m[sel].sum())
                    if code in ALARM_CODES:
                        row[f"{mode}_{code}_episodes"] = count_episodes(m, sel)
                u = unions[mode][:, [j]]
                row[f"{mode}_alarm_hours"] = int(u[sel].sum())
                row[f"{mode}_alarm_episodes"] = count_episodes(u, sel)
                row[f"{mode}_alarm_hours_per_1000_observed"] = (
                    1000.0 * row[f"{mode}_alarm_hours"] / row["observed_hours"] if row["observed_hours"] else np.nan
                )
            row["frozen_st_causal_hours"] = int(scored.st_causal[sel, j].sum())
            row["frozen_st_offline_hours"] = int(scored.st_offline[sel, j].sum())
            rows.append(row)
    return pd.DataFrame(rows)


def substitute_from_masks(panel: pd.DataFrame, scored: Scored, masks_causal: dict[str, np.ndarray]) -> pd.DataFrame:
    """substitute_flagged with the causal alarm hours of ``masks_causal``."""
    a = scored.arrays
    union = alarm_union(masks_causal)
    ti, sj = np.nonzero(union)
    flags = pd.DataFrame(
        {
            "station_key": np.asarray(a.station_keys)[sj],
            "event_time_local": a.times[ti],
            "mode": "causal",
            "is_alarm": True,
        }
    )
    ti_all, sj_all = np.nonzero(np.ones(a.pm.shape, dtype=bool))
    virtual = pd.DataFrame(
        {
            "station_key": np.asarray(a.station_keys)[sj_all],
            "event_time_local": a.times[ti_all],
            "virtual_pm25": scored.virtual[ti_all, sj_all],
        }
    )
    base = panel.loc[:, ["station_key", "station_name", "event_time_local", "pm25"]]
    return substitute_flagged(base, flags, virtual, value_col="pm25", mode="causal")


def case_with_substituted_model(case: pd.DataFrame, sub: pd.DataFrame) -> pd.DataFrame:
    """Old locked model at each case origin, on raw and on substituted input."""
    mat = load_matrix_alerts()
    day = mat[(mat["station_name"] == CASE_STATION)
              & (mat["event_time_local"].dt.strftime("%Y-%m-%d") == CASE_DAY)].reset_index(drop=True)
    old = load_old_model()
    rec = recompute_pm25_features(day, sub, value_col="pm25_used")
    pred, proba = predict_old(old, rec)
    add = pd.DataFrame({"event_time_local": day["event_time_local"],
                        "old_model_proba_substituted": np.round(proba, 6),
                        "old_model_pred_substituted": pred})
    return case.merge(add, on="event_time_local", how="left")


def read_case_dwh_status(day: str = CASE_DAY) -> tuple[pd.DataFrame | None, str]:
    """data_quality_status for all stations on the case day, read-only. None if unreachable."""
    try:
        from dotenv import load_dotenv

        load_dotenv(C.ROOT / ".env")
        from src.eda.db import read_sql

        frame = read_sql(
            """
            select s.station_name, f.event_time_local, f.pm25_ug_m3, f.data_quality_status
            from dwh.fact_air_quality_hourly f
            join dwh.dim_station s on f.station_key = s.station_key
            where f.event_time_local >= %(start)s::timestamp
              and f.event_time_local < %(end)s::timestamp
            """,
            {"start": f"{day} 00:00:00", "end": str(pd.Timestamp(day) + pd.Timedelta(days=1))},
        )
        frame["event_time_local"] = pd.to_datetime(frame["event_time_local"])
        return frame, "dwh.fact_air_quality_hourly (read-only)"
    except Exception as exc:  # database optional
        return None, f"unavailable: {type(exc).__name__}: {str(exc).splitlines()[0][:160]}"


def case_table(scored: Scored, masks: dict[str, dict[str, np.ndarray]], pm_used: np.ndarray) -> tuple[pd.DataFrame, dict]:
    a = scored.arrays
    j = a.station_names.index(CASE_STATION)
    day = _rows_between(a.times, f"{CASE_DAY} 00:00:00", f"{CASE_DAY} 23:00:00")
    idx = np.flatnonzero(day)
    rows = pd.DataFrame(
        {
            "station_name": CASE_STATION,
            "event_time_local": a.times[idx],
            "observed_pm25": a.pm[idx, j],
            "virtual_pm25": np.round(scored.virtual[idx, j], 1),
            "z": np.round(scored.z[idx, j], 2),
            "pm25_used_causal": np.round(pm_used[idx, j], 1),
            "pm10": scored.pm10[idx, j],
        }
    )
    for mode in ("causal", "offline"):
        rows[f"{mode}_reasons"] = [
            "+".join(code for code in (*ALARM_CODES, "PM25_GT_PM10") if masks[mode][code][t, j]) for t in idx
        ]
    rows["frozen_st_causal"] = scored.st_causal[idx, j]
    rows["frozen_st_offline"] = scored.st_offline[idx, j]
    others = [k for k in range(len(a.station_names)) if k != j]
    rows["others_min_pm25"] = np.nanmin(a.pm[np.ix_(idx, others)], axis=1)
    rows["others_max_pm25"] = np.nanmax(a.pm[np.ix_(idx, others)], axis=1)
    for k in others:
        rows[f"pm25_{a.station_names[k]}"] = a.pm[idx, k]
    old = pd.read_parquet(C.PREDICTIONS_OLD, columns=["station_key", "event_time_local", "proba_locked",
                                                      "pred_locked", "y_alert", "y_pm25_target"])
    old["event_time_local"] = pd.to_datetime(old["event_time_local"])
    key = a.station_keys[j]
    old = old[old["station_key"] == key].rename(columns={
        "proba_locked": "old_model_proba_origin", "pred_locked": "old_model_pred_origin",
        "y_alert": "old_label_y_alert_tplus1", "y_pm25_target": "old_label_pm25_tplus1"})
    rows = rows.merge(old.drop(columns="station_key"), on="event_time_local", how="left")
    status, source = read_case_dwh_status()
    if status is not None:
        own = status[status["station_name"] == CASE_STATION][["event_time_local", "data_quality_status"]]
        rows = rows.merge(own.rename(columns={"data_quality_status": "dwh_data_quality_status"}),
                          on="event_time_local", how="left")
    else:
        rows["dwh_data_quality_status"] = "DB_UNAVAILABLE"
    meta = {"dwh_status_source": source}
    if status is not None:
        at15 = status[status["event_time_local"] == pd.Timestamp(f"{CASE_DAY} 15:00:00")]
        meta["dwh_status_at_15h_all_stations"] = at15.set_index("station_name")["data_quality_status"].to_dict()
    return rows, meta


TRAIN_OOF_CACHE = C.OUT / "train_oof_virtual_cache.parquet"


def train_oof_virtual(panel: pd.DataFrame, vs, scored: Scored, log) -> np.ndarray:
    """Leave-one-train-year-out virtual on 2013-03..2015-12 (cached)."""
    from src.quality.virtual_station import oof_virtual

    a = scored.arrays
    if TRAIN_OOF_CACHE.is_file():
        long = pd.read_parquet(TRAIN_OOF_CACHE)
        wide = long.pivot(index="event_time_local", columns="station_key", values="virtual_pm25")
        return wide.reindex(index=a.times, columns=a.station_keys).to_numpy(dtype=float)
    train = split_of(a.times) == "train"
    if vs.method in ("histgb", "mlp"):
        oof = oof_virtual(vs.method, a, train)
    else:
        oof = scored.virtual.copy()
    oof[~train] = np.nan
    ti, sj = np.nonzero(train[:, None] & np.ones(a.pm.shape, dtype=bool))
    pd.DataFrame({"station_key": np.asarray(a.station_keys, dtype=np.int16)[sj], "event_time_local": a.times[ti],
                  "virtual_pm25": oof[ti, sj].astype(np.float32)}).to_parquet(TRAIN_OOF_CACHE, index=False)
    log("train out-of-fold virtual computed")
    return oof


def flags_summary_train_oof(panel: pd.DataFrame, vs, scored: Scored, th: Thresholds, log) -> pd.DataFrame:
    """Sensitivity for the station x year table: on 2013-2015 the fitted virtual
    station is in-sample, so z is shrunk. Here train years use the
    leave-one-year-out virtual instead; thresholds unchanged."""
    from dataclasses import replace

    from src.quality.virtual_station import z_scores

    oof = train_oof_virtual(panel, vs, scored, log)
    train = np.isfinite(oof).any(axis=1)
    virtual = np.where(train[:, None], oof, scored.virtual)
    virtual, resid, z = z_scores(vs, scored.arrays, virtual=virtual)
    alt = replace(scored, virtual=virtual, resid=resid, z=z)
    out = flags_summary(alt, detect(alt, th))
    out["virtual_on_train_years"] = "leave-one-year-out"
    return out


def run_flag(log) -> dict[str, Any]:
    C.OUT.mkdir(parents=True, exist_ok=True)
    th = frozen_thresholds()
    panel = load_hourly_panel()
    vs = load_virtual_station()
    scored = score_panel(panel, vs)
    log("clean panel scored")
    masks = detect(scored, th)
    a = scored.arrays
    flags = flags_long(masks, a.times, a.station_keys, a.station_names, a.pm, scored.virtual, scored.z)
    flags.to_parquet(C.OUT / "flags.parquet", index=False)
    sub = substitute_from_masks(panel, scored, masks["causal"])
    pm_used = (
        sub.pivot(index="event_time_local", columns="station_key", values="pm25_used")
        .reindex(index=a.times, columns=a.station_keys).to_numpy(dtype=float)
    )
    vser = virtual_series_frame(scored, masks, pm_used)
    vser.to_parquet(C.OUT / "virtual_series.parquet", index=False)
    summary = flags_summary(scored, masks)
    summary.to_csv(C.OUT / "flags_summary.csv", index=False)
    dim_alarm_reason().to_csv(C.OUT / "dim_alarm_reason.csv", index=False, encoding="utf-8")
    case, case_meta = case_table(scored, masks, pm_used)
    case = case_with_substituted_model(case, sub)
    case.to_csv(C.OUT / "case_20161220.csv", index=False)
    log("flags, virtual series, summary and case written")

    oof_summary = flags_summary_train_oof(panel, vs, scored, th, log)
    oof_summary.to_csv(C.OUT / "flags_summary_train_oof.csv", index=False)

    from src.quality.figures import figure_case, figure_flags_station_year

    C.FIG.mkdir(parents=True, exist_ok=True)
    figure_case(scored, masks, C.FIG / "case_20161220.png")
    figure_flags_station_year(oof_summary, C.FIG / "flags_by_station_year.png")

    counts = flags.groupby(["mode", "detector"]).size()
    report = {
        "period": {"start": str(a.times.min()), "end": str(a.times.max())},
        "thresholds": th.as_dict(),
        "virtual_station_method": vs.method,
        "flags_parquet_rows": int(len(flags)),
        "flags_rows_by_mode_detector": {f"{m}|{d}": int(n) for (m, d), n in counts.items()},
        "alarm_rows_by_mode": {m: int(flags[(flags["mode"] == m) & flags["is_alarm"]].shape[0]) for m in ("causal", "offline")},
        "alarm_station_hours_by_mode": {m: int(alarm_union(masks[m]).sum()) for m in ("causal", "offline")},
        "alarm_episodes_by_mode": {m: int(episode_ids(alarm_union(masks[m])).max(axis=0).sum()) for m in ("causal", "offline")},
        "soft_rows_by_mode": {m: int(flags[(flags["mode"] == m) & ~flags["is_alarm"]].shape[0]) for m in ("causal", "offline")},
        "virtual_series_rows": int(len(vser)),
        "substituted_station_hours_causal": int(sub["pm25_substituted"].sum()),
        "observed_station_hours": int(np.isfinite(a.pm).sum()),
        "real_data_2013_2016": {
            "causal_alarm_hours": int(summary["causal_alarm_hours"].sum()),
            "causal_alarm_episodes": int(summary["causal_alarm_episodes"].sum()),
            "offline_alarm_hours": int(summary["offline_alarm_hours"].sum()),
            "offline_alarm_episodes": int(summary["offline_alarm_episodes"].sum()),
            "observed_hours": int(summary["observed_hours"].sum()),
        },
        "case_20161220": case_meta,
    }
    return report


# ---------------------------------------------------------------------------
# inject stage
# ---------------------------------------------------------------------------


def run_inject(log) -> pd.DataFrame:
    frozen_thresholds()  # refuse before thresholds are frozen
    panel = load_hourly_panel()
    from src.quality.virtual_station import panel_arrays

    a = panel_arrays(panel)
    episodes = pd.concat(
        [plan_faults(a.times, a.station_keys, a.station_names, a.pm, r) for r in range(C.INJECT_REPLICATES)],
        ignore_index=True,
    )
    episodes.to_csv(C.OUT / "injection_log.csv", index=False)
    log(f"injection log: {len(episodes)} faults in {C.INJECT_REPLICATES} replicates")
    return episodes


# ---------------------------------------------------------------------------
# evaluate stage
# ---------------------------------------------------------------------------


def _type_grid(episodes: pd.DataFrame, shape: tuple[int, int]) -> np.ndarray:
    grid = np.full(shape, "", dtype=object)
    for ep in episodes.itertuples(index=False):
        grid[int(ep.start_idx) : int(ep.end_idx) + 1, int(ep.col)] = ep.fault_type
    return grid


def _score_rows(tag: dict[str, Any], y, pred, pm_clean_t) -> dict[str, Any]:
    return {**tag, **alert_scores(y, pred, pm_clean_t)}


def run_evaluate(log) -> dict[str, Any]:
    th: Thresholds = frozen_thresholds()
    log_path = C.OUT / "injection_log.csv"
    if not log_path.is_file():
        raise FileNotFoundError("injection_log.csv missing: run --stage inject first")
    episodes_all = pd.read_csv(log_path, parse_dates=["start", "end"])
    panel = load_hourly_panel()
    vs = load_virtual_station()
    base = score_panel(panel, vs)
    a = base.arrays
    masks_clean = detect(base, th)
    log("clean panel scored")
    split = split_of(a.times)
    test = split == "test"
    observed = np.isfinite(a.pm)
    n_sm = C.N_STATIONS * C.EVAL_SPLIT_MONTHS
    noise_scale = noise_scale_by_station(a.pm, split == "train")

    # ---- false alarms on the clean test half-year
    fa_rows = []
    for mode in ("causal", "offline"):
        for code in (*ALARM_CODES, "ALARM_UNION"):
            m = alarm_union(masks_clean[mode]) if code == "ALARM_UNION" else masks_clean[mode][code]
            fa_rows.append({"mode": mode, "detector": code, **false_alarm_rate(m, test, n_sm),
                            "observed_hours": int(observed[test].sum())})
    fa = pd.DataFrame(fa_rows)
    fa.to_csv(C.OUT / "false_alarms_clean_test.csv", index=False)

    # ---- matrix rows and the old model
    mat = load_matrix_alerts()
    test_rows = mat[mat["split"] == "test"].reset_index(drop=True)
    y = test_rows["y_alert"].to_numpy(dtype=int)
    pm_clean_t = test_rows["pm25_ug_m3"].to_numpy(dtype=float)
    old = load_old_model()
    pred_clean, _ = predict_old(old, test_rows)
    ref = alert_scores(y, pred_clean, pm_clean_t)
    if abs(ref["f1"] - 0.926969) > 5e-7 or ref["onsets_detected"] != 304:
        raise RuntimeError(f"old model does not reproduce the published test numbers: {ref}")
    log(f"old model reproduced: F1 {ref['f1']:.6f}, onsets {ref['onsets_detected']}/{ref['onsets']}")

    flip = flip_predictor()
    hist_rows = mat[mat["event_time_local"] >= pd.Timestamp("2016-06-01")].reset_index(drop=True)
    hist_test = (hist_rows["split"] == "test").to_numpy()

    def run_flip(panel_values: pd.DataFrame, value_col: str) -> np.ndarray | None:
        if flip is None:
            return None
        rec = recompute_pm25_features(hist_rows, panel_values, value_col=value_col)
        return flip(rec)[hist_test]

    down_rows: list[dict[str, Any]] = []
    clean_tag = {"scenario": "clean_test", "replicate": -1, "subset": "all_test"}
    down_rows.append(_score_rows({**clean_tag, "model": "old_locked", "input": "raw"}, y, pred_clean, pm_clean_t))
    sub_clean = substitute_from_masks(panel, base, masks_clean["causal"])
    rec_b0 = recompute_pm25_features(test_rows, sub_clean, value_col="pm25_used")
    pred_b0, _ = predict_old(old, rec_b0)
    down_rows.append(_score_rows({**clean_tag, "model": "old_locked", "input": "substituted"}, y, pred_b0, pm_clean_t))
    flip_clean_raw = run_flip(panel, "pm25")
    if flip is not None:
        down_rows.append(_score_rows({**clean_tag, "model": "h2_flip", "input": "raw"}, y, flip_clean_raw, pm_clean_t))
        down_rows.append(_score_rows({**clean_tag, "model": "h2_flip", "input": "substituted"}, y,
                                     run_flip(sub_clean, "pm25_used"), pm_clean_t))
    log("clean downstream done")

    # ---- injected replicates
    ep_tables, conf_rows, typed_rows = [], [], []
    pooled: dict[tuple[str, str], list[tuple[np.ndarray, np.ndarray, np.ndarray]]] = {}
    clean_union = {mode: alarm_union(masks_clean[mode]) for mode in masks_clean}
    for r in sorted(episodes_all["replicate"].unique()):
        eps = episodes_all[episodes_all["replicate"] == r]
        pm_c, truth = apply_faults(a.pm, eps, noise_scale)
        panel_c = corrupted_panel(panel, a.times, a.station_keys, pm_c)
        scored_c = score_panel(panel_c, vs, base=base, rows=test)
        masks_c = detect(scored_c, th)
        types = _type_grid(eps, a.pm.shape)
        for mode in ("causal", "offline"):
            union = alarm_union(masks_c[mode])
            conf_rows.append({"replicate": r, "mode": mode, **hourly_confusion(truth, union, observed, test),
                              "collateral_alarm_hours": collateral_alarm_hours(union, clean_union[mode], truth, test)})
            ep_tables.append(episode_table(eps, masks_c[mode], clean_union[mode], a.pm, pm_c, mode=mode))
            for ftype in C.FAULT_TYPES:
                tm = truth & (types == ftype)
                typed_rows.append({"replicate": r, "mode": mode, "fault_type": ftype,
                                   "fault_hours": int(tm.sum()), "fault_hours_flagged": int((tm & union).sum())})
        # downstream
        rec_a = recompute_pm25_features(test_rows, panel_c, value_col="pm25")
        sub_c = substitute_from_masks(panel_c, scored_c, masks_c["causal"])
        rec_b = recompute_pm25_features(test_rows, sub_c, value_col="pm25_used")
        aff = affected_rows(rec_a, test_rows)
        preds = {("old_locked", "corrupted"): predict_old(old, rec_a)[0],
                 ("old_locked", "substituted"): predict_old(old, rec_b)[0],
                 ("old_locked", "clean_reference"): pred_clean}
        if flip is not None:
            preds[("h2_flip", "corrupted")] = run_flip(panel_c, "pm25")
            preds[("h2_flip", "substituted")] = run_flip(sub_c, "pm25_used")
            preds[("h2_flip", "clean_reference")] = flip_clean_raw
        for (model, inp), pred in preds.items():
            tag = {"scenario": "injected_test", "replicate": int(r), "model": model, "input": inp}
            down_rows.append(_score_rows({**tag, "subset": "all_test"}, y, pred, pm_clean_t))
            down_rows.append(_score_rows({**tag, "subset": "affected_rows"}, y[aff], pred[aff], pm_clean_t[aff]))
            pooled.setdefault((model, inp), []).append((y[aff], pred[aff], pm_clean_t[aff]))
        log(f"replicate {r}: {len(eps)} faults, affected test rows {int(aff.sum())}")

    episodes_eval = pd.concat(ep_tables, ignore_index=True)
    episodes_eval.to_csv(C.OUT / "injection_episodes.csv", index=False)
    conf = pd.DataFrame(conf_rows)
    conf.to_csv(C.OUT / "hourly_confusion_by_replicate.csv", index=False)
    typed = pd.DataFrame(typed_rows)

    # ---- injection_results.csv: per mode x fault type
    res_rows = []
    for mode in ("causal", "offline"):
        e_mode = episodes_eval[episodes_eval["mode"] == mode]
        groups = [(ft, e_mode[e_mode["fault_type"] == ft]) for ft in C.FAULT_TYPES]
        groups.append(("ALL_DESIGNED", e_mode[e_mode["fault_type"].isin(C.DESIGNED_FAULTS)]))
        for name, g in groups:
            det = g[g["detected"]]
            mat_g = g[g["material"]]
            t_sel = typed[(typed["mode"] == mode) & (typed["fault_type"].isin(
                C.DESIGNED_FAULTS if name == "ALL_DESIGNED" else [name]))]
            res_rows.append({
                "mode": mode,
                "fault_type": name,
                "designed_for": "no (unseen)" if name in C.UNSEEN_FAULTS else "yes",
                "replicates": int(g["replicate"].nunique()),
                "episodes": int(len(g)),
                "detected": int(len(det)),
                "episode_recall": float(len(det) / len(g)) if len(g) else np.nan,
                "material_episodes": int(len(mat_g)),
                "material_detected": int(mat_g["detected"].sum()),
                "material_recall": float(mat_g["detected"].mean()) if len(mat_g) else np.nan,
                "chance_hit_rate": float(g["chance_hit_clean"].mean()) if len(g) else np.nan,
                "delay_median_h": float(det["delay_hours"].median()) if len(det) else np.nan,
                "delay_mean_h": float(det["delay_hours"].mean()) if len(det) else np.nan,
                "delay_p90_h": float(det["delay_hours"].quantile(0.9)) if len(det) else np.nan,
                "fault_hours": int(t_sel["fault_hours"].sum()),
                "fault_hours_flagged": int(t_sel["fault_hours_flagged"].sum()),
                "hourly_recall": float(t_sel["fault_hours_flagged"].sum() / t_sel["fault_hours"].sum())
                if t_sel["fault_hours"].sum() else np.nan,
            })
    results = pd.DataFrame(res_rows)
    results.to_csv(C.OUT / "injection_results.csv", index=False)

    conf_sum = conf.groupby("mode")[["tp", "fn", "fp", "tn", "collateral_alarm_hours"]].sum().reset_index()
    conf_sum["replicates"] = conf["replicate"].nunique()
    conf_sum["precision"] = conf_sum["tp"] / (conf_sum["tp"] + conf_sum["fp"])
    conf_sum["recall"] = conf_sum["tp"] / (conf_sum["tp"] + conf_sum["fn"])
    conf_sum["false_positive_rate"] = conf_sum["fp"] / (conf_sum["fp"] + conf_sum["tn"])
    conf_sum.to_csv(C.OUT / "hourly_confusion.csv", index=False)

    # ---- downstream summary
    down = pd.DataFrame(down_rows)
    down.to_csv(C.OUT / "downstream_by_replicate.csv", index=False)
    summ_rows = []
    keys = ["scenario", "model", "input", "subset"]
    for key, g in down.groupby(keys, sort=False):
        row = dict(zip(keys, key))
        row["replicates"] = int((g["replicate"] >= 0).sum()) or 0
        row["n_mean"] = float(g["n"].mean())
        for col in ("f1", "precision", "recall", "onsets_detected", "onsets_per_1000", "fp", "fn"):
            row[f"{col}_mean"] = float(g[col].mean())
            row[f"{col}_min"] = float(g[col].min())
            row[f"{col}_max"] = float(g[col].max())
        row["onsets_mean"] = float(g["onsets"].mean())
        for side in ("up", "down", "all"):
            for col in (f"switch_{side}_accuracy", f"switch_{side}_correct"):
                row[f"{col}_mean"] = float(g[col].mean())
                row[f"{col}_min"] = float(g[col].min())
                row[f"{col}_max"] = float(g[col].max())
            row[f"switch_{side}_n_mean"] = float(g[f"switch_{side}_n"].mean())
        if row["scenario"] == "injected_test" and row["subset"] == "affected_rows":
            parts = pooled[(row["model"], row["input"])]
            yy = np.concatenate([p[0] for p in parts])
            pp = np.concatenate([p[1] for p in parts])
            mm = np.concatenate([p[2] for p in parts])
            s = alert_scores(yy, pp, mm)
            row.update({f"pooled_{k}": v for k, v in s.items()})
        summ_rows.append(row)
    if flip is None:
        summ_rows.append({"scenario": "injected_test", "model": "h2_flip", "input": "substituted",
                          "subset": "pending", "note": f"pending: {C.FLIP_BUNDLE.relative_to(C.ROOT)} not found"})
    downstream = pd.DataFrame(summ_rows)
    downstream.to_csv(C.OUT / "downstream_alert_impact.csv", index=False)

    # ---- clean-label sensitivity
    offline_union = alarm_union(masks_clean["offline"])
    key_pos = {k: j for j, k in enumerate(a.station_keys)}
    t_idx = a.times.get_indexer(pd.to_datetime(test_rows["target_time_local"]))
    j_idx = test_rows["station_key"].map(key_pos).to_numpy()
    label_flagged = offline_union[t_idx, j_idx]
    origin_flagged = offline_union[a.times.get_indexer(test_rows["event_time_local"]), j_idx]
    cl_rows = []
    models = {"old_locked": pred_clean}
    if flip is not None:
        models["h2_flip"] = flip_clean_raw
    for model, pred in models.items():
        for subset, keep in (("all_test", np.ones(len(y), dtype=bool)), ("drop_label_hour_flagged_offline", ~label_flagged)):
            cl_rows.append({"model": model, "subset": subset, "dropped": int((~keep).sum()),
                            **alert_scores(y[keep], pred[keep], pm_clean_t[keep])})
    if flip is None:
        cl_rows.append({"model": "h2_flip", "subset": "pending", "dropped": np.nan})
    clean_label = pd.DataFrame(cl_rows)
    clean_label.to_csv(C.OUT / "clean_label_sensitivity.csv", index=False)

    from src.quality.figures import figure_downstream, figure_injection_recall

    figure_injection_recall(results, C.FIG / "injection_recall.png")
    figure_downstream(downstream, C.FIG / "downstream_affected_f1.png")

    causal_union_fa = fa[(fa["mode"] == "causal") & (fa["detector"] == "ALARM_UNION")].iloc[0]
    evaluation = {
        "old_model_reproduced": {"f1": ref["f1"], "onsets_detected": ref["onsets_detected"], "onsets": ref["onsets"]},
        "clean_test_false_alarm_episodes_per_station_month_causal": float(causal_union_fa["alarm_episodes_per_station_month"]),
        "clean_test_alarm_episodes_causal": int(causal_union_fa["alarm_episodes"]),
        "clean_test_alarm_hours_causal": int(causal_union_fa["alarm_hours"]),
        "injection": {
            "replicates": int(episodes_all["replicate"].nunique()),
            "faults": int(len(episodes_all)),
            "fault_station_hours_mean_per_replicate": float(conf[conf["mode"] == "causal"].eval("tp + fn").mean()),
            "test_observed_station_hours": int(observed[test].sum()),
        },
        "label_hours_flagged_offline_in_test": int(label_flagged.sum()),
        "origin_hours_flagged_offline_in_test": int(origin_flagged.sum()),
        "h2_flip": "ran" if flip is not None else f"pending ({C.FLIP_BUNDLE.relative_to(C.ROOT)} not found)",
    }
    if flip is not None:
        import hashlib
        from datetime import datetime, timezone

        evaluation["h2_flip_bundle"] = {
            "path": str(C.FLIP_BUNDLE.relative_to(C.ROOT)).replace("\\", "/"),
            "sha256": hashlib.sha256(C.FLIP_BUNDLE.read_bytes()).hexdigest(),
            "modified_utc": datetime.fromtimestamp(C.FLIP_BUNDLE.stat().st_mtime, tz=timezone.utc).isoformat(),
            "note": "rows from 2016-06-01 passed to add_flip_features so neighbour clock lags exist at the test start",
        }
    return evaluation


def merge_report(section: str, payload: dict[str, Any]) -> None:
    path = C.OUT / "quality_report.json"
    report = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    report[section] = payload
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=_default) + "\n", encoding="utf-8")


def _default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp,)):
        return str(o)
    raise TypeError(type(o))

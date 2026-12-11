#!/usr/bin/env python3
"""Data Guardian step A: multi-pollutant Isolation Forest next to the frozen H1 monitor.

Stages:
    fit     build the causal features, fit the forest on train, apply
            THRESHOLD_RULE on clean validation -> isolation/threshold_val.json,
            isolation/iforest.joblib. Touches no test hour.
    test    refuses unless IF_FROZEN_THRESHOLDS (src/quality/multi_pollutant.py)
            equals threshold_val.json AND a recomputation of the validation
            selection with the saved forest. Then: false alarms on clean val/test,
            the 20 seeded injection replicates of H1 (same plan, same seed),
            recall per fault type for H1 / forest / both, day-block bootstrap,
            the city-wide x3 check (validation windows), the 2016-12-20 case,
            the slide figure.

Example:
    python scripts/run_multi_pollutant.py --stage fit
    (copy thresholds into IF_FROZEN_THRESHOLDS)
    python scripts/run_multi_pollutant.py --stage test
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.quality import constants as C  # noqa: E402
from src.quality import multi_pollutant as MP  # noqa: E402
from src.quality.detectors import count_episodes  # noqa: E402

T0 = time.time()
CASE_STATION = "Wanshouxigong"
CASE_HOUR = pd.Timestamp("2016-12-20 15:00")
DETECTORS = ("old_guardian", "isolation_forest", "both", "isolation_forest_ungated", "both_ungated")
DETECTOR_VI = {
    "old_guardian": "Người gác cũ (H1)",
    "isolation_forest": "Isolation Forest",
    "both": "Cả hai",
    "isolation_forest_ungated": "Isolation Forest không cổng |z|",
    "both_ungated": "H1 + IF không cổng",
}
FAULT_VI = {
    "DROP": "Tụt về 3 µg/m³ (1–3 giờ)",
    "SPIKE": "Nhảy ×3–5 (1–3 giờ)",
    "STUCK": "Đứng số (6–48 giờ)",
    "DRIFT": "Lệch dần 20–50 % (3–14 ngày)",
    "NOISE": "Nhiễu ×3 (chưa thiết kế)",
    "ALL_DESIGNED": "Tất cả loại đã thiết kế",
}


def log(msg: str) -> None:
    print(f"[{time.time() - T0:7.1f}s] {msg}", flush=True)


def _default(o):
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, (pd.Timestamp,)):
        return str(o)
    raise TypeError(type(o))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=_default) + "\n", encoding="utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Shared state: panel arrays, causal virtual, z, features
# ---------------------------------------------------------------------------


class State:
    pass


def load_state() -> State:
    from src.quality.monitor import load_virtual_station, split_of, wide_of
    from src.quality.panel import load_hourly_panel
    from src.quality.pipeline import TRAIN_OOF_CACHE
    from src.quality.virtual_station import panel_arrays, z_scores

    st = State()
    panel = load_hourly_panel()
    st.vs = load_virtual_station()
    a = panel_arrays(panel)
    st.arrays = a
    st.split = split_of(a.times)
    st.train, st.val, st.test = (st.split == s for s in ("train", "val", "test"))
    st.pol = {"pm25": a.pm}
    for p in MP.POLLUTANTS[1:]:
        st.pol[p] = wide_of(panel, a, p)
    del panel
    log("panel loaded")
    virtual_fit = st.vs.predict(a)
    oof = pd.read_parquet(TRAIN_OOF_CACHE)
    oof = oof.pivot(index="event_time_local", columns="station_key", values="virtual_pm25")
    oof = oof.reindex(index=a.times, columns=a.station_keys).to_numpy(dtype=float)
    use_oof = st.train[:, None] & np.isfinite(oof)
    st.virtual = np.where(use_oof, oof, virtual_fit)
    st.oof_share_train = float(use_oof[st.train].mean())
    _, _, st.z = z_scores(st.vs, a, virtual=st.virtual)
    # cross-check the fitted virtual with H1's stored series on val/test
    vs_store = pd.read_parquet(C.OUT / "virtual_series.parquet",
                               columns=["station_key", "event_time_local", "virtual_pm25", "alarm_causal"])
    w = vs_store.pivot(index="event_time_local", columns="station_key", values="virtual_pm25")
    w = w.reindex(index=a.times, columns=a.station_keys).to_numpy(dtype=float)
    vt = st.val | st.test
    rel = np.abs(w[vt] - virtual_fit[vt]) / np.maximum(1.0, np.abs(virtual_fit[vt]))
    st.virtual_check_max_rel = float(np.nanmax(rel))
    if st.virtual_check_max_rel > 1e-4:
        raise RuntimeError(f"fitted virtual differs from virtual_series.parquet: {st.virtual_check_max_rel}")
    h1 = vs_store.pivot(index="event_time_local", columns="station_key", values="alarm_causal")
    st.h1_clean = h1.reindex(index=a.times, columns=a.station_keys).fillna(False).to_numpy(dtype=bool)
    del vs_store, w, h1
    st.fill = MP.train_fill_values(st.pol, st.train)
    st.X, st.scorable = MP.build_features(st.pol, st.z, st.fill)
    log(f"features built: {st.X.shape}, train rows with OOF virtual {st.oof_share_train:.3f}")
    return st


def imputation_stats(st: State) -> dict:
    out = {}
    for name, rows in (("train", st.train), ("val", st.val), ("test", st.test)):
        sc = st.scorable & rows[:, None]
        d = {"scored_hours": int(sc.sum())}
        for p in MP.POLLUTANTS[1:]:
            miss = ~np.isfinite(st.pol[p]) & sc
            d[f"{p}_missing_share"] = float(miss.sum() / sc.sum())
        d["z_missing_share"] = float((~np.isfinite(st.z) & sc).sum() / sc.sum())
        out[name] = d
    return out


# ---------------------------------------------------------------------------
# fit
# ---------------------------------------------------------------------------


def stage_fit() -> None:
    MP.OUT_DIR.mkdir(parents=True, exist_ok=True)
    st = load_state()
    model = MP.fit_forest(st.X, st.scorable, st.train)
    log(f"forest fit on {int((st.scorable & st.train[:, None]).sum())} train station-hours")
    joblib.dump({"model": model, "fill": st.fill, "feature_names": MP.FEATURE_NAMES,
                 "params": MP.IF_PARAMS}, MP.MODEL_PATH, compress=3)
    score = MP.anomaly_score(model, st.X, st.scorable, rows=st.train | st.val)
    sel = {v: MP.select_threshold(score, st.z, st.val, v) for v in MP.VARIANTS}
    for v in MP.VARIANTS:
        tr = MP.alarms(score, st.z, sel[v]["threshold"], v) & st.train[:, None]
        n_sm_train = C.N_STATIONS * len(pd.period_range("2013-03", "2015-12", freq="M"))
        sel[v]["train_alarm_episodes"] = count_episodes(tr, st.train)
        sel[v]["train_alarm_episodes_per_station_month"] = sel[v]["train_alarm_episodes"] / n_sm_train
        sel[v]["train_alarm_hours"] = int(tr.sum())
        log(f"{v}: threshold {sel[v]['threshold']} -> {sel[v]['val_alarm_episodes']} val episodes, "
            f"{sel[v]['val_alarm_hours']} hours")
    write_json(MP.THRESHOLD_JSON, {
        "rule": MP.THRESHOLD_RULE,
        "budget_episodes_per_station_month": MP.BUDGET_EPISODES_PER_STATION_MONTH,
        "val_station_months": MP.VAL_STATION_MONTHS,
        "z_gate": MP.Z_GATE,
        "primary_variant": MP.PRIMARY_VARIANT,
        "if_params": MP.IF_PARAMS,
        "features": list(MP.FEATURE_NAMES),
        "locf_hours": MP.LOCF_HOURS,
        "selection": sel,
        "imputation": imputation_stats(st),
        "train_rows_with_oof_virtual_share": st.oof_share_train,
        "virtual_check_max_rel_diff": st.virtual_check_max_rel,
        "created_at": _now(),
        "note": "No test-period hour was scored when this file was written.",
    })
    log(f"wrote {MP.THRESHOLD_JSON}")


# ---------------------------------------------------------------------------
# test
# ---------------------------------------------------------------------------


def episode_starts_by_day(mask: np.ndarray, rows: np.ndarray, times: pd.DatetimeIndex, day0: pd.Timestamp,
                          n_days: int) -> np.ndarray:
    sub = mask[rows]
    starts = sub & ~np.vstack([np.zeros((1, sub.shape[1]), dtype=bool), sub[:-1]])
    t_idx = np.nonzero(starts)[0]
    days = ((times[rows][t_idx].normalize() - day0).days).to_numpy()
    return np.bincount(days, minlength=n_days).astype(float)


def rescore_corrupted(st: State, model, pm_c: np.ndarray, rows: np.ndarray):
    """z, features and score with PM2.5 replaced by ``pm_c``; virtual re-predicted on ``rows`` and the hour after."""
    from src.quality.virtual_station import z_scores

    arrays_c = replace(st.arrays, pm=pm_c)
    touched = rows | np.concatenate([[False], rows[:-1]])
    idx = np.flatnonzero(touched)
    virtual_c = st.virtual.copy()
    virtual_c[idx] = st.vs.predict(arrays_c, rows=idx)
    _, _, z_c = z_scores(st.vs, arrays_c, virtual=virtual_c)
    pol_c = dict(st.pol)
    pol_c["pm25"] = pm_c
    return z_c, pol_c, virtual_c


def city_wide_check(st: State, model, thr: dict) -> dict:
    """Validation windows (22:00-03:00 from the 7th and 21st of each month 2016-01..06, the
    7 Feb one is Tết eve): x3 at all 12 stations. Counts alarms not already in the clean run,
    inside the window and the hour after it."""
    starts = [pd.Timestamp(f"2016-{m:02d}-{d:02d} 22:00") for m in range(1, 7) for d in (7, 21)]
    times = st.arrays.times
    win = np.zeros(len(times), dtype=bool)
    for s in starts:
        win |= (times >= s) & (times <= s + pd.Timedelta(hours=5))
    after = win | np.concatenate([[False], win[:-1]])
    clean_score = MP.anomaly_score(model, st.X, st.scorable, rows=after)
    from src.quality.detectors import spike_masks

    out = {"windows": [str(s) for s in starts], "hours_per_window": 6,
           "station_hours_in_windows": int((st.scorable & win[:, None]).sum())}
    cases = {
        "city_x3_pm25_pm10": (("pm25", "pm10"), None),
        "city_x3_pm25_only": (("pm25",), None),
        "control_one_station_x3_pm25_pm10": (("pm25", "pm10"), 4),
    }
    for name, (cols, one) in cases.items():
        pol_m = dict(st.pol)
        colmask = np.zeros(st.arrays.pm.shape[1], dtype=bool)
        if one is None:
            colmask[:] = True
        else:
            colmask[one] = True
        sel = win[:, None] & colmask[None, :]
        for p in cols:
            pol_m[p] = np.where(sel, st.pol[p] * 3.0, st.pol[p])
        z_m, _, virtual_m = rescore_corrupted(st, model, pol_m["pm25"], win)
        X_m, sc_m = MP.build_features(pol_m, z_m, st.fill)
        score_m = MP.anomaly_score(model, X_m, sc_m, rows=after)
        res = {"multiplied": list(cols), "stations": "all 12" if one is None else st.arrays.station_names[one]}
        target = after[:, None] & colmask[None, :] & sc_m
        for v in MP.VARIANTS:
            clean_a = MP.alarms(clean_score, st.z, thr[v], v)
            new = MP.alarms(score_m, z_m, thr[v], v) & ~clean_a & target
            hit_windows = sum(bool(new[(times >= s) & (times <= s + pd.Timedelta(hours=6))].any()) for s in starts)
            res[v] = {"new_alarm_station_hours": int(new.sum()), "windows_with_new_alarm": int(hit_windows),
                      "station_hours_checked": int(target.sum())}
        _, up = spike_masks(z_m, pol_m["pm25"], virtual_m, C.FROZEN_THRESHOLDS["k_drop"], C.FROZEN_THRESHOLDS["k_up"])
        res["h1_spike_up_station_hours"] = int((up & target).sum())
        zz = z_m[target]
        res["z_abs_max"] = float(np.nanmax(np.abs(zz)))
        res["z_abs_ge_gate_station_hours"] = int((np.abs(zz) >= MP.Z_GATE).sum())
        res["score_max_in_target"] = float(np.nanmax(score_m[target]))
        out[name] = res
        log(f"city check {name}: {res}")
    return out


def case_day(st: State, score: np.ndarray, thr: dict) -> list[dict]:
    j = st.arrays.station_names.index(CASE_STATION)
    rows = []
    for h in range(13, 18):
        t = pd.Timestamp(f"2016-12-20 {h:02d}:00")
        i = st.arrays.times.get_loc(t)
        rows.append({
            "event_time_local": str(t), "station": CASE_STATION,
            "pm25": float(st.pol["pm25"][i, j]), "pm10": float(st.pol["pm10"][i, j]), "co": float(st.pol["co"][i, j]),
            "virtual_pm25": float(st.virtual[i, j]), "z": float(st.z[i, j]),
            "if_score": float(score[i, j]) if np.isfinite(score[i, j]) else None,
            "threshold_gated": thr["gated"], "threshold_ungated": thr["ungated"],
            "alarm_if_gated": bool(MP.alarms(score[i : i + 1, j : j + 1], st.z[i : i + 1, j : j + 1], thr["gated"], "gated")[0, 0]),
            "alarm_if_ungated": bool(MP.alarms(score[i : i + 1, j : j + 1], st.z[i : i + 1, j : j + 1], thr["ungated"], "ungated")[0, 0]),
            "alarm_h1_causal": bool(st.h1_clean[i, j]),
            "if_score_rank_in_test": None,
        })
    test_scores = score[st.test][np.isfinite(score[st.test])]
    for r in rows:
        if r["if_score"] is not None:
            r["if_score_rank_in_test"] = int((test_scores > r["if_score"]).sum()) + 1
            r["test_scored_hours"] = int(len(test_scores))
    return rows


def stage_test() -> None:
    from src.classification.block_bootstrap import percentile_ci, resample_weights
    from src.quality.inject import apply_faults, noise_scale_by_station, plan_faults

    frozen = MP.frozen_thresholds()  # refuses when None or != threshold_val.json
    bundle = joblib.load(MP.MODEL_PATH)
    model = bundle["model"]
    st = load_state()
    if not np.allclose(bundle["fill"], st.fill):
        raise RuntimeError("train fill values differ from the saved forest")
    # --- guard: recompute the validation selection with the saved forest, before any test hour
    score_val = MP.anomaly_score(model, st.X, st.scorable, rows=st.val)
    recomputed = {v: MP.select_threshold(score_val, st.z, st.val, v)["threshold"] for v in MP.VARIANTS}
    MP.check_against(frozen, recomputed, "a recomputation of the validation selection")
    log(f"threshold guard passed: {frozen}")

    # --- clean scores, all hours
    score = MP.anomaly_score(model, st.X, st.scorable)
    a = st.arrays
    times = a.times
    clean = {
        "old_guardian": st.h1_clean,
        "isolation_forest": MP.alarms(score, st.z, frozen["gated"], "gated"),
        "isolation_forest_ungated": MP.alarms(score, st.z, frozen["ungated"], "ungated"),
    }
    clean["both"] = clean["old_guardian"] | clean["isolation_forest"]
    clean["both_ungated"] = clean["old_guardian"] | clean["isolation_forest_ungated"]
    n_sm = C.N_STATIONS * C.EVAL_SPLIT_MONTHS
    h1_test_eps = count_episodes(st.h1_clean, st.test)
    if h1_test_eps != 33:
        raise RuntimeError(f"H1 clean test episodes {h1_test_eps} != 33 in false_alarms_clean_test.csv")

    # --- scores file
    ti, sj = np.nonzero(np.ones(score.shape, dtype=bool))
    pd.DataFrame({
        "station_key": np.asarray(a.station_keys, dtype=np.int16)[sj],
        "event_time_local": times[ti],
        "split": pd.Categorical(st.split[ti]),
        "if_score": score[ti, sj].astype(np.float32),
        "z": st.z[ti, sj].astype(np.float32),
        "alarm_if_gated": clean["isolation_forest"][ti, sj],
        "alarm_if_ungated": clean["isolation_forest_ungated"][ti, sj],
        "alarm_h1_causal": st.h1_clean[ti, sj],
    }).to_parquet(MP.OUT_DIR / "scores.parquet", index=False)
    del ti, sj
    log("clean scores written")

    # --- injection: H1's plan, regenerated with H1's code and checked against its log
    log_h1 = pd.read_csv(C.OUT / "injection_log.csv", parse_dates=["start", "end"])
    plan = pd.concat([plan_faults(a.times, a.station_keys, a.station_names, a.pm, r)
                      for r in range(C.INJECT_REPLICATES)], ignore_index=True)
    key_cols = ["replicate", "fault_id", "fault_type", "col", "start_idx", "end_idx", "noise_seed"]
    if not plan[key_cols].reset_index(drop=True).equals(log_h1[key_cols].reset_index(drop=True)) or \
            not np.allclose(plan["param"], log_h1["param"]):
        raise RuntimeError("regenerated injection plan differs from artifacts/quality/injection_log.csv")
    log(f"injection plan reproduced: {len(plan)} faults")
    h1_eps = pd.read_csv(C.OUT / "injection_episodes.csv")
    h1_eps = h1_eps[h1_eps["mode"] == "causal"].set_index("fault_id")
    noise_scale = noise_scale_by_station(a.pm, st.train)
    rows_out = []
    hourly = []
    for r in range(C.INJECT_REPLICATES):
        eps = plan[plan["replicate"] == r].reset_index(drop=True)
        pm_c, truth = apply_faults(a.pm, eps, noise_scale)
        z_c, pol_c, _ = rescore_corrupted(st, model, pm_c, st.test)
        X_c, sc_c = MP.build_features(pol_c, z_c, st.fill)
        score_c = MP.anomaly_score(model, X_c, sc_c, rows=st.test)
        del X_c
        res = {"fault_id": eps["fault_id"].to_numpy()}
        for v, name in (("gated", "isolation_forest"), ("ungated", "isolation_forest_ungated")):
            m = MP.alarms(score_c, z_c, frozen[v], v) & st.test[:, None]
            det, delay = MP.window_hits(m, eps)
            chance, _ = MP.window_hits(clean[name], eps)
            res[f"{name}_detected"] = det
            res[f"{name}_delay_h"] = delay
            res[f"{name}_chance_hit"] = chance
            obs_t = np.isfinite(pm_c) & st.test[:, None]
            hourly.append({"replicate": r, "detector": name, "tp": int((truth & m).sum()),
                           "fp": int((~truth & m & obs_t).sum()), "fault_hours": int(truth.sum())})
        df = pd.DataFrame(res)
        df.insert(0, "replicate", r)
        rows_out.append(df)
        log(f"replicate {r}: {len(eps)} faults, IF gated hits {int(df['isolation_forest_detected'].sum())}, "
            f"ungated {int(df['isolation_forest_ungated_detected'].sum())}")
    ep = pd.concat(rows_out, ignore_index=True)
    ep = ep.merge(plan[["fault_id", "fault_type", "station_name", "start", "n_hours", "param"]], on="fault_id")
    h1 = h1_eps[["detected", "delay_hours", "chance_hit_clean", "material", "max_abs_change_ug"]]
    ep = ep.merge(h1.rename(columns={"detected": "old_guardian_detected", "delay_hours": "old_guardian_delay_h",
                                     "chance_hit_clean": "old_guardian_chance_hit"}),
                  left_on="fault_id", right_index=True, how="left")
    if ep["old_guardian_detected"].isna().any():
        raise RuntimeError("a fault has no H1 row in injection_episodes.csv")
    ep["old_guardian_detected"] = ep["old_guardian_detected"].astype(bool)
    for both, other in (("both", "isolation_forest"), ("both_ungated", "isolation_forest_ungated")):
        ep[f"{both}_detected"] = ep["old_guardian_detected"] | ep[f"{other}_detected"]
        ep[f"{both}_delay_h"] = ep[["old_guardian_delay_h", f"{other}_delay_h"]].min(axis=1)
        ep[f"{both}_chance_hit"] = ep["old_guardian_chance_hit"].astype(bool) | ep[f"{other}_chance_hit"]
    ep.to_csv(MP.OUT_DIR / "injection_episodes_if.csv", index=False)

    # --- day-block bootstrap: resample test days, all replicates' faults and clean episodes on that day
    day0 = times[st.test][0].normalize()
    n_days = int((times[st.test][-1].normalize() - day0).days) + 1
    W = resample_weights(n_days)
    ep_day = ((pd.to_datetime(ep["start"]).dt.normalize() - day0).dt.days).to_numpy()

    def per_day(values: np.ndarray, sel: np.ndarray) -> np.ndarray:
        return np.bincount(ep_day[sel], weights=values[sel].astype(float), minlength=n_days)

    rec_rows = []
    groups = [(ft, ep["fault_type"].to_numpy() == ft) for ft in C.FAULT_TYPES]
    groups.append(("ALL_DESIGNED", ep["fault_type"].isin(C.DESIGNED_FAULTS).to_numpy()))
    order = ["DROP", "SPIKE", "STUCK", "DRIFT", "ALL_DESIGNED", "NOISE"]
    groups = sorted(groups, key=lambda g: order.index(g[0]))
    ones = np.ones(len(ep))
    for ft, sel in groups:
        n_b = W @ per_day(ones, sel)
        old_b = W @ per_day(ep["old_guardian_detected"].to_numpy(), sel)
        mat = sel & ep["material"].astype(bool).to_numpy()
        for d in DETECTORS:
            det = ep[f"{d}_detected"].to_numpy()
            d_b = W @ per_day(det, sel)
            with np.errstate(invalid="ignore", divide="ignore"):
                rec_b = d_b / n_b
                delta_b = (d_b - old_b) / n_b
            lo, hi = percentile_ci(rec_b)
            dlo, dhi = percentile_ci(delta_b)
            delays = ep.loc[sel & det, f"{d}_delay_h"]
            rec_rows.append({
                "fault_type": ft, "fault_type_vi": FAULT_VI[ft], "detector": d, "detector_vi": DETECTOR_VI[d],
                "designed_for": "no (unseen)" if ft in C.UNSEEN_FAULTS else "yes",
                "episodes": int(sel.sum()), "detected": int(det[sel].sum()),
                "recall": float(det[sel].mean()), "recall_ci_lo": lo, "recall_ci_hi": hi,
                "material_episodes": int(mat.sum()), "material_detected": int(det[mat].sum()),
                "material_recall": float(det[mat].mean()) if mat.any() else np.nan,
                "chance_hit_rate": float(ep.loc[sel, f"{d}_chance_hit"].astype(bool).mean()),
                "delay_median_h": float(delays.median()) if len(delays) else np.nan,
                "delta_recall_vs_old": float(det[sel].mean() - ep.loc[sel, "old_guardian_detected"].mean()),
                "delta_ci_lo": dlo if d != "old_guardian" else 0.0,
                "delta_ci_hi": dhi if d != "old_guardian" else 0.0,
            })
    recall = pd.DataFrame(rec_rows)
    recall.to_csv(MP.OUT_DIR / "recall_by_fault_type.csv", index=False)
    log("recall table written")

    # --- false alarms (clean val and test) with bootstrap of the test delta
    fa_rows = []
    old_days = episode_starts_by_day(clean["old_guardian"], st.test, times, day0, n_days)
    for d in DETECTORS:
        m = clean[d]
        days = episode_starts_by_day(m, st.test, times, day0, n_days)
        fa_b = (W @ days) / n_sm
        dfa_b = (W @ (days - old_days)) / n_sm
        for split, rows in (("val", st.val), ("test", st.test)):
            n = count_episodes(m, rows)
            row = {"detector": d, "detector_vi": DETECTOR_VI[d], "split": split, "alarm_episodes": n,
                   "alarm_episodes_per_station_month": n / n_sm, "alarm_hours": int(m[rows].sum()),
                   "observed_hours": int(np.isfinite(a.pm[rows]).sum())}
            if split == "test":
                lo, hi = percentile_ci(fa_b)
                dlo, dhi = percentile_ci(dfa_b)
                row.update({"per_station_month_ci_lo": lo, "per_station_month_ci_hi": hi,
                            "delta_vs_old_per_station_month": (n - h1_test_eps) / n_sm,
                            "delta_ci_lo": dlo if d != "old_guardian" else 0.0,
                            "delta_ci_hi": dhi if d != "old_guardian" else 0.0})
            fa_rows.append(row)
    fa = pd.DataFrame(fa_rows)
    fa.to_csv(MP.OUT_DIR / "false_alarms.csv", index=False)
    hourly_df = pd.DataFrame(hourly).groupby("detector")[["tp", "fp", "fault_hours"]].sum().reset_index()
    log("false-alarm table written")

    # --- overlap on clean test: how many IF episodes H1 already had
    overlap = {}
    for d in ("isolation_forest", "isolation_forest_ungated"):
        from src.quality.detectors import episode_ids

        ids = episode_ids(clean[d] & st.test[:, None])
        n_ep = 0
        n_shared = 0
        for j in range(ids.shape[1]):
            for e in np.unique(ids[:, j][ids[:, j] > 0]):
                n_ep += 1
                n_shared += bool(st.h1_clean[ids[:, j] == e, j].any())
        overlap[d] = {"test_episodes": n_ep, "also_flagged_by_h1": n_shared}

    city = city_wide_check(st, model, frozen)
    case = case_day(st, score, frozen)
    log(f"case: {case}")
    write_json(MP.OUT_DIR / "summary.json", {
        "thresholds": frozen, "threshold_guard": {"val_recomputation": recomputed, "passed": True},
        "h1_clean_test_episodes_check": h1_test_eps,
        "hourly_injected": hourly_df.to_dict(orient="records"),
        "clean_test_overlap_with_h1": overlap,
        "city_wide_check_val_windows": city,
        "case_20161220": case,
        "bootstrap": {"unit": "test calendar day (all replicates' faults starting that day, clean episodes "
                              "starting that day)", "days": n_days, "resamples": int(W.shape[0]), "seed": 42},
        "created_at": _now(),
    })
    figure(recall)
    log("test stage done")


# ---------------------------------------------------------------------------
# figure
# ---------------------------------------------------------------------------


def figure(recall: pd.DataFrame | None = None) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import to_rgb

    if recall is None:
        recall = pd.read_csv(MP.OUT_DIR / "recall_by_fault_type.csv")
    cols = [("old_guardian", "Người gác cũ", "#2a78d6"), ("isolation_forest", "Isolation Forest", "#eb6834"),
            ("both", "Cả hai", "#1baf7a")]
    types = ["DROP", "SPIKE", "STUCK", "DRIFT", "NOISE"]
    labels = ["Tụt về 3 µg/m³\n(1–3 giờ)", "Nhảy ×3–5\n(1–3 giờ)", "Đứng số\n(6–48 giờ)",
              "Lệch dần 20–50 %\n(3–14 ngày)", "Nhiễu ×3 (loại lỗi\nchưa thiết kế)"]
    fig, ax = plt.subplots(figsize=(9.2, 5.2), dpi=200)
    ax.set_xlim(0, 1 + len(cols))
    ax.set_ylim(len(types) + 1.55, -0.2)
    ax.axis("off")
    for c, (_, head, color) in enumerate(cols):
        ax.text(1.5 + c, 0.25, head, ha="center", va="center", fontsize=11.5, fontweight="bold", color=color)
    for r, ft in enumerate(types):
        y = r + 1
        ax.text(0.02, y, labels[r], ha="left", va="center", fontsize=10, color="#1f2937")
        ax.axhline(y - 0.5, color="#e5e7eb", lw=0.8)
        for c, (det, _, color) in enumerate(cols):
            row = recall[(recall["fault_type"] == ft) & (recall["detector"] == det)].iloc[0]
            v = float(row["recall"])
            rgb = np.array(to_rgb(color))
            shade = 1 - (1 - rgb) * (0.12 + 0.6 * v)
            ax.add_patch(plt.Rectangle((1.06 + c, y - 0.42), 0.88, 0.84, color=shade, lw=0))
            txt = f"{100 * v:.0f} %" if v >= 0.005 or v == 0 else "<1 %"
            ax.text(1.5 + c, y - 0.08, txt, ha="center", va="center", fontsize=13, fontweight="bold",
                    color="white" if v > 0.55 else "#111827")
            ax.text(1.5 + c, y + 0.25, f"{int(row['detected'])}/{int(row['episodes'])} lỗi",
                    ha="center", va="center", fontsize=7.5, color="white" if v > 0.55 else "#475569")
    fa = pd.read_csv(MP.OUT_DIR / "false_alarms.csv")
    fa = fa[fa["split"] == "test"].set_index("detector")
    y = len(types) + 1.0
    ax.axhline(y - 0.45, color="#94a3b8", lw=1.0)
    ax.text(0.02, y, "Báo nhầm / trạm / tháng\n(nửa cuối 2016, dữ liệu sạch)", ha="left", va="center",
            fontsize=9, color="#475569")
    for c, (det, _, color) in enumerate(cols):
        ax.text(1.5 + c, y, f"{fa.loc[det, 'alarm_episodes_per_station_month']:.2f}".replace('.', ','), ha="center", va="center",
                fontsize=11, color="#334155")
    fig.suptitle("Tỉ lệ bắt được lỗi cảm biến giả lập, theo loại lỗi", x=0.02, ha="left", fontsize=13.5,
                 fontweight="bold", color="#111827")
    fig.text(0.01, 0.01, "760 lỗi tiêm vào nửa cuối 2016 (20 lần lặp, cùng kế hoạch H1). "
             "Bắt được = có ít nhất một giờ báo động trong thời gian lỗi. Nguồn: recall_by_fault_type.csv",
             fontsize=7, color="#94a3b8")
    MP.FIG_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(MP.FIG_DIR / "recall_by_fault_type.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    log("figure written")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", required=True, choices=["fit", "test", "figure"])
    args = parser.parse_args(argv)
    if args.stage == "fit":
        stage_fit()
    elif args.stage == "test":
        stage_test()
    else:
        figure()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

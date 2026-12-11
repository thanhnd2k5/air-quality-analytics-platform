"""Stages of scripts/run_advice.py: thresholds (val) → test → windows → export.

Inputs: artifacts/classification_v3/horizons/predictions/hNN.parquet (H3, not retrained).
Outputs: artifacts/advice/.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from src.advice.constants import (
    BASELINE_LABEL_VI,
    BASELINES,
    BLOCK_DAYS,
    BOOTSTRAP_REPS,
    BOOTSTRAP_SEED,
    DECISION_HOUR,
    DISCLAIMER_VI,
    GROUPS,
    HJ633_LEVEL,
    HORIZONS,
    LEVEL_NAMES_VI,
    LEVEL_RANGES,
    MIN_OBSERVED_HOURS_IN_SLOT,
    PM_CUT_GRID,
    PRIMARY_TRUTH,
    RULE_MAX_F1,
    SAFE_MEANING_VI,
    SCORE_VARIANT,
    SLOT_HOURS,
    SOURCES,
    TRUTH_SLOT,
    TRUTH_TARGET_HOUR,
    ADVICE_VI,
    advice_level,
)
from src.advice.core import (
    band_text,
    bootstrap_scores,
    choose_cut,
    group_calls,
    hourly_observations,
    lookup,
    merge_windows,
    slot_max_level,
    slot_truth,
    unsafe_score,
    unsafe_truth,
)

ROOT = Path(__file__).resolve().parents[2]
H3_DIR = ROOT / "artifacts" / "classification_v3" / "horizons"
PRED_DIR = H3_DIR / "predictions"
OUT = ROOT / "artifacts" / "advice"
STATION_CSV = ROOT / "data" / "raw" / "reference" / "stations.csv"

METHODS = ("model", *BASELINES)
SCORE_METRICS = (
    "recall",
    "precision",
    "f1",
    "false_alarms",
    "false_alarm_rate",
    "safe_reliability",
    "safe_found",
    "missed_unsafe",
    "called_safe",
    "share_truly_safe",
)
COLS = [
    "station_key",
    "event_time_local",
    "target_time_local",
    "split",
    "horizon_h",
    "pm25_ug_m3",
    "y_pm25_target",
    "y_level",
    "pred_level_smooth",
    "ps_level_0",
    "ps_level_1",
    "ps_level_2",
    "ps_level_3",
    "p_level_0",
    "p_level_1",
    "p_level_2",
    "p_level_3",
]

Log = Callable[[str], None]


def _load(h: int, split: str | None = None) -> pd.DataFrame:
    f = pd.read_parquet(PRED_DIR / f"h{h:02d}.parquet", columns=COLS)
    if split is not None:
        f = f[f["split"] == split].reset_index(drop=True)
    return f


def _observations() -> pd.Series:
    frames = [
        pd.read_parquet(
            PRED_DIR / f"h{h:02d}.parquet",
            columns=["station_key", "event_time_local", "pm25_ug_m3", "target_time_local", "y_pm25_target"],
        )
        for h in HORIZONS
    ]
    return hourly_observations(frames)


def _baseline_values(f: pd.DataFrame, obs: pd.Series) -> dict[str, np.ndarray]:
    """PM2.5 the two simple rules read; both are known at the origin t."""
    return {
        "persistence_now": f["pm25_ug_m3"].to_numpy(dtype=float),
        "same_hour_today": lookup(
            obs, f["station_key"].to_numpy(), pd.to_datetime(f["target_time_local"]) - pd.Timedelta(hours=24)
        ),
    }


def _json_default(o):
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return None if not np.isfinite(o) else float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, pd.Timestamp):
        return o.isoformat()
    raise TypeError(type(o))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, default=_json_default, separators=(",", ":")), encoding="utf-8")


def _bool(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else bool(x)


def _clean(x):
    if isinstance(x, float) and not np.isfinite(x):
        return None
    return x


# ---------------------------------------------------------------------------
# Stage 1: cut-offs on validation
# ---------------------------------------------------------------------------
def run_thresholds(log: Log) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    obs = _observations()
    rows = []
    for h in HORIZONS:
        f = _load(h, "val")
        base = _baseline_values(f, obs)
        for g in GROUPS:
            y = unsafe_truth(f["y_level"], g.unsafe_min_level)
            scores = {"model": unsafe_score(f, g.unsafe_min_level, SCORE_VARIANT), **base}
            for method, s in scores.items():
                grid = PM_CUT_GRID if method in BASELINES else None
                kw = {"grid": grid} if grid else {}
                c = choose_cut(y, s, g.rule, g.recall_target, **kw)
                rows.append({"group": g.key, "horizon_h": h, "method": method, **c})
        log(f"val h={h}: {len(f)} rows")
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "val_cutoffs.csv", index=False)
    def pick(gk: str, m: str, h: int, col: str):
        sel = table[(table["group"] == gk) & (table["method"] == m) & (table["horizon_h"] == h)]
        return sel[col].iloc[0]

    cuts = {g.key: {m: {str(h): float(pick(g.key, m, h, "cut")) for h in HORIZONS} for m in METHODS} for g in GROUPS}
    _write_json(
        OUT / "val_cutoffs.json",
        {
            "split": "val (2016-01-01 … 2016-06-29 origins)",
            "score_variant": SCORE_VARIANT,
            "unsafe_rule": "unsafe when score >= cut (model: P(unsafe); baselines: PM2.5 µg/m³)",
            "cuts": cuts,
            "target_reached": {
                g.key: {str(h): _bool(pick(g.key, "model", h, "target_reached")) for h in HORIZONS}
                for g in GROUPS
            },
        },
    )
    return {"rows": len(table)}


def _cuts() -> dict:
    path = OUT / "val_cutoffs.json"
    if not path.exists():
        raise SystemExit("run --stage thresholds first")
    return json.loads(path.read_text(encoding="utf-8"))["cuts"]


def _long(res: dict, keys: dict, scope: str) -> list[dict]:
    out = []
    for method, m in res["methods"].items():
        for metric in SCORE_METRICS:
            v = m[metric]
            out.append({**keys, "scope": scope, "method": method, "metric": metric, "point": v["point"],
                        "ci_lo": v["ci"][0], "ci_hi": v["ci"][1], "n_rows": res["n_rows"], "n_blocks": res["n_blocks"]})
    for pair, entry in res["pairs"].items():
        for metric in SCORE_METRICS:
            v = entry[metric]
            out.append({**keys, "scope": scope, "method": pair, "metric": metric, "point": v["point"],
                        "ci_lo": v["ci"][0], "ci_hi": v["ci"][1], "n_rows": res["n_rows"], "n_blocks": res["n_blocks"]})
    return out


# ---------------------------------------------------------------------------
# Stage 2: test, every origin hour, per group × horizon (read once)
# ---------------------------------------------------------------------------
def run_test(log: Log) -> dict:
    cuts = _cuts()
    obs = _observations()
    rows: list[dict] = []
    pooled: dict[str, list] = {g.key: [] for g in GROUPS}
    for h in HORIZONS:
        f = _load(h, "test")
        base = _baseline_values(f, obs)
        for g in GROUPS:
            y = unsafe_truth(f["y_level"], g.unsafe_min_level)
            preds = {"model": group_calls(unsafe_score(f, g.unsafe_min_level, SCORE_VARIANT), cuts[g.key]["model"][str(h)])}
            for b in BASELINES:
                preds[b] = group_calls(base[b], cuts[g.key][b][str(h)])
            keys = {"group": g.key, "horizon_h": str(h)}
            rows += _long(bootstrap_scores(f["event_time_local"], y, {"model": preds["model"]}), keys, "all_rows")
            rows += _long(
                bootstrap_scores(f["event_time_local"], y, preds, [("model", b) for b in BASELINES]), keys, "common_rows"
            )
            pooled[g.key].append(pd.DataFrame({"t": f["event_time_local"].to_numpy(), "y": y, **preds}))
        log(f"test h={h}: {len(f)} rows")
    for g in GROUPS:
        p = pd.concat(pooled[g.key], ignore_index=True)
        keys = {"group": g.key, "horizon_h": "all"}
        rows += _long(bootstrap_scores(p["t"], p["y"], {"model": p["model"].to_numpy()}), keys, "all_rows")
        rows += _long(
            bootstrap_scores(p["t"], p["y"], {m: p[m].to_numpy() for m in METHODS}, [("model", b) for b in BASELINES]),
            keys,
            "common_rows",
        )
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "test_metrics.csv", index=False)
    return {"rows": len(table)}


# ---------------------------------------------------------------------------
# Stage 3: tomorrow's safe slots from the 21:00 bulletin, test
# ---------------------------------------------------------------------------
def _slots(split: str, obs: pd.Series, cuts: dict) -> pd.DataFrame:
    parts = []
    for h in HORIZONS:
        f = _load(h, split)
        f = f[pd.to_datetime(f["event_time_local"]).dt.hour == DECISION_HOUR].reset_index(drop=True)
        base = _baseline_values(f, obs)
        out = pd.DataFrame(
            {
                "station_key": f["station_key"].to_numpy(),
                "origin": pd.to_datetime(f["event_time_local"]).to_numpy(),
                "horizon_h": h,
                "slot_start": pd.to_datetime(f["target_time_local"]).to_numpy(),
                "pm25_at_origin": f["pm25_ug_m3"].to_numpy(),
                "pred_level": f["pred_level_smooth"].to_numpy(),
                "y_level_target": f["y_level"].to_numpy(),
                "y_pm25_target": f["y_pm25_target"].to_numpy(),
                **{f"ps_{k}": f[f"ps_level_{k}"].to_numpy() for k in range(4)},
            }
        )
        mx, n_obs = slot_max_level(obs, out["station_key"].to_numpy(), out["slot_start"].to_numpy())
        out["slot_max_level"] = mx
        out["slot_n_obs"] = n_obs
        # highest observed PM2.5 in the slot, for the web's "Xem lại" line
        vals = np.vstack([
            lookup(obs, out["station_key"].to_numpy(), out["slot_start"] + pd.Timedelta(hours=k)) for k in range(SLOT_HOURS)
        ])
        with np.errstate(all="ignore"):
            out["slot_max_pm25"] = np.where(np.isfinite(vals).any(axis=0), np.nanmax(np.where(np.isfinite(vals), vals, -np.inf), axis=0), np.nan)
        for g in GROUPS:
            score = unsafe_score(f, g.unsafe_min_level, SCORE_VARIANT)
            out[f"{g.key}__p"] = score
            out[f"{g.key}__model"] = group_calls(score, cuts[g.key]["model"][str(h)])
            for b in BASELINES:
                out[f"{g.key}__{b}"] = group_calls(base[b], cuts[g.key][b][str(h)])
            out[f"{g.key}__truth_slot"] = slot_truth(mx, n_obs, g.unsafe_min_level)
            out[f"{g.key}__truth_target"] = unsafe_truth(f["y_level"], g.unsafe_min_level)
        parts.append(out)
    s = pd.concat(parts, ignore_index=True)
    s["day"] = (s["origin"] + pd.Timedelta(days=1)).dt.normalize()
    return s.sort_values(["station_key", "day", "horizon_h"]).reset_index(drop=True)


def _window_reliability(s: pd.DataFrame, gkey: str, method: str, truth: str) -> dict:
    """Merged windows called safe: share in which no slot turned out unsafe (point value only)."""
    n_win = n_ok = 0
    hours_called = []
    for _, day in s.groupby(["station_key", "day"], sort=False):
        day = day.sort_values("horizon_h")
        if len(day) != len(HORIZONS):
            continue
        calls = day[f"{gkey}__{method}"].to_numpy()
        tru = day[f"{gkey}__{truth}"].to_numpy()
        starts = day["slot_start"].dt.hour.to_numpy()
        wins = merge_windows(list(starts), [True if c == 0 else (None if c < 0 else False) for c in calls])
        hours_called.append(sum(b - a for a, b in wins))
        for a, b in wins:
            inside = (starts >= a) & (starts < b)
            t = tru[inside]
            if (t < 0).any():
                continue
            n_win += 1
            n_ok += int((t == 0).all())
    return {
        "n_windows": n_win,
        "windows_fully_safe": n_ok,
        "share_windows_fully_safe": (n_ok / n_win) if n_win else None,
        "mean_safe_hours_called_per_day": float(np.mean(hours_called)) if hours_called else None,
        "n_days_full": len(hours_called),
    }


def run_windows(log: Log) -> dict:
    cuts = _cuts()
    obs = _observations()
    s = _slots("test", obs, cuts)
    s.to_parquet(OUT / "slots_test.parquet", index=False)
    log(f"slots: {len(s)} rows, {s[['station_key', 'day']].drop_duplicates().shape[0]} station-days")
    rows: list[dict] = []
    extra = []
    for g in GROUPS:
        for truth in (TRUTH_SLOT, TRUTH_TARGET_HOUR):
            col = f"{g.key}__truth_{'slot' if truth == TRUTH_SLOT else 'target'}"
            y = s[col].to_numpy()
            keys = {"group": g.key, "truth": truth}
            rows += _long(bootstrap_scores(s["origin"], y, {"model": s[f"{g.key}__model"].to_numpy()}), keys, "all_rows")
            rows += _long(
                bootstrap_scores(
                    s["origin"], y, {m: s[f"{g.key}__{m}"].to_numpy() for m in METHODS}, [("model", b) for b in BASELINES]
                ),
                keys,
                "common_rows",
            )
            for m in METHODS:
                extra.append({"group": g.key, "truth": truth, "method": m,
                              **_window_reliability(s, g.key, m, "truth_slot" if truth == TRUTH_SLOT else "truth_target")})
    pd.DataFrame(rows).to_csv(OUT / "safe_window_metrics.csv", index=False)
    pd.DataFrame(extra).to_csv(OUT / "safe_window_merged.csv", index=False)
    return {"rows": len(rows)}


# ---------------------------------------------------------------------------
# Stage 4: export for the API + slide figure
# ---------------------------------------------------------------------------
def _metric(table: pd.DataFrame, **q) -> dict | None:
    sel = table
    for k, v in q.items():
        sel = sel[sel[k].astype(str) == str(v)]
    if sel.empty:
        return None
    r = sel.iloc[0]
    return {"point": _clean(float(r["point"])), "ci": [_clean(float(r["ci_lo"])), _clean(float(r["ci_hi"]))]}


def _station_names() -> dict[int, str]:
    st = pd.read_csv(STATION_CSV)
    return {int(r.station_id): str(r.station_name) for r in st.itertuples()}


def _caveats() -> list[str]:
    out = []
    try:
        lock = json.loads((H3_DIR / "model_lock.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        lock = {}
    if lock.get("feature_set") == "sentinel":
        share = ""
        try:
            lag = json.loads((H3_DIR / "sentinel_ablation" / "val_lag_sensitivity_h24.json").read_text(encoding="utf-8"))
            parts = [
                f"cũ {k} giờ còn {max(0.0, float(v['share_of_lag0_macro_f1_gain'])) * 100:.0f}%"
                for k, v in sorted(lag.get("lags", {}).items(), key=lambda kv: int(kv[0]))
                if int(k) in (3, 6, 12) and "share_of_lag0_macro_f1_gain" in v
            ]
            if parts:
                share = f" Kiểm tra trên validation ở tầm {lag['horizon_h']} giờ: nếu dữ liệu trạm gác {', '.join(parts)} phần hơn."
        except (OSError, ValueError, KeyError):
            pass
        out.append(
            "Mô hình báo trước cả ngày (H3) dùng nhóm \"Trạm gác ngoài Bắc Kinh\" (thời tiết tái phân tích ERA5 lúc t), "
            "đã ngấm một phần quan trắc sau t, nên các con số ở đây là mức trần cho bản chạy thời gian thực." + share
        )
    out.append(
        "Các mốc 35 / 75 / 115 µg/m³ của HJ 633-2012 dành cho trung bình 24 giờ; ở đây áp cho từng giờ như H3."
    )
    out.append(
        f"Mỗi ô 3 giờ được dự báo bằng giờ đầu ô; kết quả thật của ô lấy giờ xấu nhất trong {SLOT_HOURS} giờ "
        f"(cần ít nhất {MIN_OBSERVED_HOURS_IN_SLOT} giờ có số đo)."
    )
    return out


def run_export(log: Log) -> dict:
    cuts_doc = json.loads((OUT / "val_cutoffs.json").read_text(encoding="utf-8"))
    val = pd.read_csv(OUT / "val_cutoffs.csv")
    test = pd.read_csv(OUT / "test_metrics.csv", dtype={"horizon_h": str})
    win = pd.read_csv(OUT / "safe_window_metrics.csv")
    merged = pd.read_csv(OUT / "safe_window_merged.csv")
    s = pd.read_parquet(OUT / "slots_test.parquet")
    names = _station_names()

    groups = []
    for g in GROUPS:
        gv = val[(val["group"] == g.key) & (val["method"] == "model")].sort_values("horizon_h")
        per_h = []
        for h in [*map(str, HORIZONS), "all"]:
            q = {"group": g.key, "horizon_h": h, "scope": "all_rows", "method": "model"}
            per_h.append(
                {
                    "horizon_h": h,
                    "cut": cuts_doc["cuts"][g.key]["model"].get(h),
                    "target_reached_val": cuts_doc["target_reached"][g.key].get(h),
                    **{m: _metric(test, **q, metric=m) for m in ("recall", "precision", "false_alarm_rate", "false_alarms", "missed_unsafe")},
                    "n_rows": int(test[(test["group"] == g.key) & (test["horizon_h"] == h) & (test["scope"] == "all_rows")]["n_rows"].iloc[0]),
                }
            )
        windows = {}
        for truth in (TRUTH_SLOT, TRUTH_TARGET_HOUR):
            wq = {"group": g.key, "truth": truth, "scope": "common_rows"}
            windows[truth] = {
                "methods": {
                    m: {met: _metric(win, **wq, method=m, metric=met)
                        for met in ("safe_reliability", "safe_found", "missed_unsafe", "called_safe", "recall", "false_alarm_rate")}
                    for m in METHODS
                },
                "pairs": {
                    b: {met: _metric(win, **wq, method=f"model_minus_{b}", metric=met)
                        for met in ("safe_reliability", "safe_found", "missed_unsafe", "recall")}
                    for b in BASELINES
                },
                "share_truly_safe": _metric(win, **wq, method="model", metric="share_truly_safe"),
                "n_slots": int(win[(win["group"] == g.key) & (win["truth"] == truth) & (win["scope"] == "common_rows")]["n_rows"].iloc[0]),
                "merged": {
                    r.method: {
                        "share_windows_fully_safe": _clean(float(r.share_windows_fully_safe)) if pd.notna(r.share_windows_fully_safe) else None,
                        "n_windows": int(r.n_windows),
                        "mean_safe_hours_called_per_day": _clean(float(r.mean_safe_hours_called_per_day)),
                    }
                    for r in merged[(merged["group"] == g.key) & (merged["truth"] == truth)].itertuples()
                },
            }
        groups.append(
            {
                "key": g.key,
                "label_vi": g.label_vi,
                "unsafe_min_level": g.unsafe_min_level,
                "band_vi": band_text(g),
                "rule": g.rule,
                "rule_vi": (
                    "ngưỡng có F1 cao nhất trên validation"
                    if g.rule == RULE_MAX_F1
                    else f"ngưỡng lớn nhất còn bắt được ≥ {g.recall_target * 100:.0f}% giờ không an toàn trên validation"
                ),
                "recall_target": g.recall_target,
                "why_vi": g.why_vi,
                "advice_vi": list(ADVICE_VI[g.key]),
                "val": [
                    {"horizon_h": int(r.horizon_h), "cut": float(r.cut), "recall": float(r.recall),
                     "precision": _clean(float(r.precision)), "false_alarm_rate": float(r.false_alarm_rate)}
                    for r in gv.itertuples()
                ],
                "test": per_h,
                "windows": windows,
            }
        )

    days = sorted(s["day"].dt.strftime("%Y-%m-%d").unique())
    doc = {
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model_version": "v3_horizons",
        "score_variant": SCORE_VARIANT,
        "decision_hour": DECISION_HOUR,
        "slot_hours": SLOT_HOURS,
        "horizons": list(HORIZONS),
        "primary_truth": PRIMARY_TRUTH,
        "levels": [
            {"level": k, "name_vi": LEVEL_NAMES_VI[k], "range": LEVEL_RANGES[k], "hj633": HJ633_LEVEL[k]} for k in range(4)
        ],
        "baselines": [{"key": b, "label_vi": BASELINE_LABEL_VI[b], "rule_vi": BASELINES[b]} for b in BASELINES],
        "bootstrap": {"block_days": BLOCK_DAYS, "reps": BOOTSTRAP_REPS, "seed": BOOTSTRAP_SEED, "ci": 0.95},
        "test_period": {"first_day": days[0], "last_day": days[-1]},
        "stations": [{"station_key": k, "station_name": names.get(k, str(k))} for k in sorted(s["station_key"].unique())],
        "groups": groups,
        "sources": list(SOURCES),
        "disclaimer_vi": DISCLAIMER_VI,
        "safe_meaning_vi": SAFE_MEANING_VI,
        "caveats_vi": _caveats(),
    }
    _write_json(OUT / "groups.json", doc)

    sizes = []
    for st, frame in s.groupby("station_key"):
        sizes.append(_export_station(int(st), names.get(int(st), str(st)), frame))
    log(f"station files: max {max(sizes) / 1024:.0f} KB")
    from src.advice.figures import run_figures

    run_figures(OUT, log)
    return {"stations": len(sizes), "max_kb": max(sizes) / 1024}


def default_day(frame: pd.DataFrame) -> str | None:
    """Fixed rule, outcomes only (no prediction is read): among days with all 8 slots whose true
    slot outcome differs between Người khỏe mạnh and the sensitive groups in at least one slot,
    and has at least one truly safe slot for the sensitive groups, the median by date."""
    ok = []
    for day, d in frame.groupby("day"):
        if len(d) != len(HORIZONS):
            continue
        hs, ch = d["healthy__truth_slot"].to_numpy(), d["children__truth_slot"].to_numpy()
        if (hs != ch).any() and (ch == 0).any():
            ok.append(day)
    if not ok:
        return None
    return pd.Timestamp(sorted(ok)[len(ok) // 2]).strftime("%Y-%m-%d")


def _export_station(station_key: int, name: str, frame: pd.DataFrame) -> int:
    days = []
    for day, d in frame.groupby("day", sort=True):
        d = d.sort_values("horizon_h")
        by_h = {int(r.horizon_h): r for r in d.itertuples()}
        slots = []
        for h in HORIZONS:
            r = by_h.get(h)
            start = (pd.Timestamp(day) + pd.Timedelta(hours=h - 3)).hour
            if r is None:
                slots.append({"h": h, "start_hour": start, "available": False})
                continue
            slots.append(
                {
                    "h": h,
                    "start_hour": start,
                    "available": True,
                    "pred_level": int(r.pred_level),
                    "p_levels": [round(float(getattr(r, f"ps_{k}")), 4) for k in range(4)],
                    "obs_max_level": int(r.slot_max_level) if r.slot_max_level >= 0 else None,
                    "obs_max_pm25": None if pd.isna(r.slot_max_pm25) else round(float(r.slot_max_pm25), 1),
                    "obs_n_hours": int(r.slot_n_obs),
                }
            )
        gout = {}
        for g in GROUPS:
            calls, truth, probs, adv = [], [], [], []
            for sl in slots:
                r = by_h.get(sl["h"])
                if r is None:
                    calls.append(None), truth.append(None), probs.append(None), adv.append(None)
                    continue
                c = int(getattr(r, f"{g.key}__model"))
                t = int(getattr(r, f"{g.key}__truth_slot"))
                calls.append(None if c < 0 else bool(c))
                truth.append(None if t < 0 else bool(t))
                probs.append(round(float(getattr(r, f"{g.key}__p")), 4))
                adv.append(advice_level(int(r.pred_level), bool(c == 1), g.unsafe_min_level) if c >= 0 else None)
            starts = [sl["start_hour"] for sl in slots]
            gout[g.key] = {
                "p_unsafe": probs,
                "unsafe": calls,
                "truth_unsafe": truth,
                "advice_level": adv,
                "windows": merge_windows(starts, [None if c is None else (not c) for c in calls]),
                "truth_windows": merge_windows(starts, [None if t is None else (not t) for t in truth]),
            }
        first = d.iloc[0]
        days.append(
            {
                "date": pd.Timestamp(day).strftime("%Y-%m-%d"),
                "issued_at": pd.Timestamp(first.origin).strftime("%Y-%m-%dT%H:%M"),
                "pm25_at_issue": None if pd.isna(first.pm25_at_origin) else round(float(first.pm25_at_origin), 1),
                "slots": slots,
                "groups": gout,
            }
        )
    doc = {
        "station_key": station_key,
        "station_name": name,
        "decision_hour": DECISION_HOUR,
        "default_date": default_day(frame),
        "default_rule_vi": (
            "Ngày mặc định theo luật cố định, chỉ đọc số đo thật: trung vị theo thời gian của các ngày đủ 8 ô mà kết quả "
            "thật khác nhau giữa người khỏe mạnh và nhóm nhạy cảm, và nhóm nhạy cảm có ít nhất một ô an toàn."
        ),
        "days": days,
    }
    path = OUT / "safe_hours" / f"station_{station_key:02d}.json"
    _write_json(path, doc)
    return path.stat().st_size

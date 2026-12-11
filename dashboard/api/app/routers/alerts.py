"""PM2.5 exceedance alerts (main mining task): confusion matrices + alert timeline.

/api/alerts/v3/* adds the v3 models (H2 state-switch at 1 h, H3 four-level alerts at +3 … +24 h).
"""

import csv
import json
from datetime import date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.artifacts import artifacts_path
from app.coerce import as_float
from app.db import fetch_all, fetch_one, get_db
from app.errors import EmptyMartError
from app.v3_strip import (
    CURVE_LINE_LABEL_VI,
    CURVE_MODE_ASSUMED,
    CURVE_MODES,
    DEFAULT_ORIGIN_RULE_VI,
    STRIP_HORIZONS,
    V3_HORIZONS,
    bootstrap_mode,
    default_origin,
    display_variant,
    gap_end,
    horizons_text,
    per_horizon_counts,
    product_curve_mode,
    strip_cells,
)
from app.schemas.alerts import (
    AlertMeta,
    AlertPoint,
    AlertSummary,
    AlertTimeline,
    AlertV3Explanation,
    AlertV3ExplainGroup,
    AlertV3HorizonCurve,
    AlertV3Horizons,
    AlertV3Next24,
    AlertV3DeltaCI,
    AlertV3Point,
    AlertV3Side,
    AlertV3Summary,
    AlertV3Timeline,
    ConfusionMatrix,
    HorizonCurveLine,
    HorizonCurvePoint,
    HorizonScore,
    LevelScores,
    Next24Cell,
    StationAlertMetrics,
    SwitchAccuracy,
    SwitchBreakdown,
)

router = APIRouter(prefix="/alerts", tags=["alerts"])

SplitFilter = Literal["train", "val", "test"]


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


def _matrix(tp: int, fp: int, fn: int, tn: int, onsets: int, detected: int) -> ConfusionMatrix:
    precision = _ratio(tp, tp + fp)
    recall = _ratio(tp, tp + fn)
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and (precision + recall) > 0
        else None
    )
    return ConfusionMatrix(
        tp=tp, fp=fp, fn=fn, tn=tn,
        accuracy=_ratio(tp + tn, tp + fp + fn + tn),
        precision=precision, recall=recall, f1=f1,
        onsets=onsets, onsets_detected=detected,
    )


def _f1(tp: int, fp: int, fn: int) -> float | None:
    return _ratio(2 * tp, 2 * tp + fp + fn)


@router.get("/meta", response_model=AlertMeta)
def alerts_meta(db: Session = Depends(get_db)) -> AlertMeta:
    row = fetch_one(
        db,
        """
        SELECT MIN(target_time)::date AS min_day, MAX(target_time)::date AS max_day
        FROM mart.mart_pm25_alerts
        WHERE split = 'test'
        """,
    )
    if not row or row["min_day"] is None:
        raise EmptyMartError("mart.mart_pm25_alerts is empty")
    end = row["max_day"]
    return AlertMeta(
        data_min=row["min_day"],
        data_max=end,
        default_from=end - timedelta(days=6),
        default_to=end,
    )


@router.get("/summary", response_model=AlertSummary)
def alerts_summary(
    db: Session = Depends(get_db),
    split: SplitFilter = Query("test"),
) -> AlertSummary:
    row = fetch_one(
        db,
        """
        SELECT
            COUNT(*)::int AS n,
            MAX(model_version) AS model_version,
            MAX(alert_threshold) AS alert_threshold,
            MAX(probability_cutoff) AS probability_cutoff,
            COUNT(*) FILTER (WHERE outcome = 'TP')::int AS m_tp,
            COUNT(*) FILTER (WHERE outcome = 'FP')::int AS m_fp,
            COUNT(*) FILTER (WHERE outcome = 'FN')::int AS m_fn,
            COUNT(*) FILTER (WHERE outcome = 'TN')::int AS m_tn,
            COUNT(*) FILTER (WHERE persistence_outcome = 'TP')::int AS p_tp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FP')::int AS p_fp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FN')::int AS p_fn,
            COUNT(*) FILTER (WHERE persistence_outcome = 'TN')::int AS p_tn,
            COUNT(*) FILTER (WHERE is_onset)::int AS onsets,
            COUNT(*) FILTER (WHERE is_onset AND predicted_alert = 1)::int AS m_onset_hit,
            COUNT(*) FILTER (WHERE is_onset AND persistence_alert = 1)::int AS p_onset_hit
        FROM mart.mart_pm25_alerts
        WHERE split = :split
        """,
        {"split": split},
    )
    if not row or not row["n"]:
        raise EmptyMartError("mart.mart_pm25_alerts is empty")

    stations = fetch_all(
        db,
        """
        SELECT
            station_key,
            MAX(station_name) AS station_name,
            COUNT(*) FILTER (WHERE actual_alert = 1)::int AS positives,
            COUNT(*) FILTER (WHERE outcome = 'TP')::int AS m_tp,
            COUNT(*) FILTER (WHERE outcome = 'FP')::int AS m_fp,
            COUNT(*) FILTER (WHERE outcome = 'FN')::int AS m_fn,
            COUNT(*) FILTER (WHERE persistence_outcome = 'TP')::int AS p_tp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FP')::int AS p_fp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FN')::int AS p_fn
        FROM mart.mart_pm25_alerts
        WHERE split = :split
        GROUP BY station_key
        ORDER BY station_key
        """,
        {"split": split},
    )

    return AlertSummary(
        split=split,
        model_version=row["model_version"],
        alert_threshold=as_float(row["alert_threshold"]),
        probability_cutoff=as_float(row["probability_cutoff"]),
        n=row["n"],
        model=_matrix(row["m_tp"], row["m_fp"], row["m_fn"], row["m_tn"], row["onsets"], row["m_onset_hit"]),
        persistence=_matrix(
            row["p_tp"], row["p_fp"], row["p_fn"], row["p_tn"], row["onsets"], row["p_onset_hit"]
        ),
        stations=[
            StationAlertMetrics(
                station_key=s["station_key"],
                station_name=s["station_name"],
                positives=s["positives"],
                f1_model=_f1(s["m_tp"], s["m_fp"], s["m_fn"]),
                f1_persistence=_f1(s["p_tp"], s["p_fp"], s["p_fn"]),
                recall_model=_ratio(s["m_tp"], s["m_tp"] + s["m_fn"]),
                recall_persistence=_ratio(s["p_tp"], s["p_tp"] + s["p_fn"]),
            )
            for s in stations
        ],
    )


@router.get("/timeline", response_model=AlertTimeline)
def alerts_timeline(
    db: Session = Depends(get_db),
    station_key: int = Query(4),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
) -> AlertTimeline:
    meta = alerts_meta(db)
    end = min(date_to or meta.default_to, meta.data_max)
    start = max(date_from or (end - timedelta(days=6)), meta.data_min)
    if start > end:
        start = end
    rows = fetch_all(
        db,
        """
        SELECT target_time, actual_pm25, predicted_proba, actual_alert,
               predicted_alert, persistence_alert, outcome,
               probability_cutoff, alert_threshold
        FROM mart.mart_pm25_alerts
        WHERE station_key = :station_key
          AND split = 'test'
          AND target_time::date BETWEEN :start AND :end
        ORDER BY target_time
        """,
        {"station_key": station_key, "start": start, "end": end},
    )
    return AlertTimeline(
        station_key=station_key,
        date_from=start,
        date_to=end,
        probability_cutoff=as_float(rows[0]["probability_cutoff"]) if rows else None,
        alert_threshold=as_float(rows[0]["alert_threshold"]) if rows else None,
        series=[
            AlertPoint(
                target_time=r["target_time"],
                actual_pm25=as_float(r["actual_pm25"]),
                predicted_proba=as_float(r["predicted_proba"]),
                actual_alert=int(r["actual_alert"]),
                predicted_alert=int(r["predicted_alert"]),
                persistence_alert=int(r["persistence_alert"]),
                outcome=r["outcome"],
            )
            for r in rows
        ],
    )


# ---------------------------------------------------------------------------
# v3 alerts: H2 state-switch model (1 h) and H3 four-level alerts (+3 … +24 h, every 3 h).
# Source: mart.mart_pm25_alerts_v3, mart.mart_pm25_alert_v3_explanations (dbt tag v3_alerts)
# and artifacts/classification_v3/horizons/horizon_curve*.  Test split = 07–12/2016.
# ---------------------------------------------------------------------------
V3_MART = "mart.mart_pm25_alerts_v3"
V3_EXPLAIN_MART = "mart.mart_pm25_alert_v3_explanations"
V3_MODELS = {1: ("v1_locked", "v3_flip"), **{h: ("v3_horizons",) for h in STRIP_HORIZONS}}
V3_DEFAULT_MODEL = {1: "v3_flip", **{h: "v3_horizons" for h in STRIP_HORIZONS}}
HORIZON_ERROR = f"horizon phải là một trong {horizons_text()} (giờ)"
V3_ALERT_THRESHOLD = 115.0
LEVEL_NAMES_VI = ["Xanh", "Vàng", "Cam", "Đỏ"]
FAMILY_VI = {
    "hist_gradient_boosting": "HistGradientBoosting",
    "logistic_regression": "Hồi quy logistic",
    "decision_tree": "Cây quyết định",
}
BASELINE_VI = {
    "persistence": "Giữ nguyên mức hiện tại (persistence)",
    "recent_mean_24h": "Mức của trung bình 24 giờ qua",
    "climatology": "Khí hậu (tỉ lệ Đỏ theo trạm × tháng × giờ)",
    "seasonal_hour_mean": "Trung bình cùng giờ cùng mùa",
}
TARGET_VI = {"p_red": "khả năng báo Đỏ", "p_ge_cam": "khả năng báo từ Cam trở lên"}


# Day-block bootstrap CIs written by the training scripts (test split only):
#   1 h  : classification_v3/flip/bootstrap_ci.json   (v3_flip − old locked model)
#   3…24 : classification_v3/horizons/bootstrap_test.csv (shown strip − persistence; mode
#          "causal" for the raw strip, "causal_smoothed" for the smoothed one)
FLIP_CI_METRICS = {
    "f1": "f1",
    "onsets_detected": "onsets_detected",
    "false_alarms": "false_alarms",
    "switch_accuracy": "switch_accuracy",
    "switch_up_accuracy": "switch_up_accuracy",
    "switch_down_accuracy": "switch_down_accuracy",
}
LEVEL_CI_METRICS = ("macro_f1", "kappa_qw", "f1_red", "alert_f1")


def _v3_lock() -> dict:
    try:
        return json.loads(
            (artifacts_path() / "classification_v3" / "horizons" / "model_lock.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}


def _v3_delta_ci(model_version: str, horizon: int, split: str) -> dict[str, AlertV3DeltaCI]:
    """Bootstrap CIs of the model's gain; {} when the artifact is missing or does not cover the request."""
    if split != "test":
        return {}
    folder = artifacts_path() / "classification_v3"
    variant = display_variant(_v3_lock()) if model_version == "v3_horizons" else "raw"
    out: dict[str, AlertV3DeltaCI] = {}
    try:
        if horizon == 1 and model_version == "v3_flip":
            data = json.loads((folder / "flip" / "bootstrap_ci.json").read_text(encoding="utf-8"))
            comp = data.get("comparisons", {}).get("v3_flip_minus_old_locked_histgb", {})
            for key, name in FLIP_CI_METRICS.items():
                m = comp.get(name)
                if m and len(m.get("ci", [])) == 2:
                    out[key] = AlertV3DeltaCI(
                        versus="v1_locked", delta=float(m["point"]), ci_lo=float(m["ci"][0]), ci_hi=float(m["ci"][1])
                    )
        elif horizon in STRIP_HORIZONS and model_version == "v3_horizons":
            with (folder / "horizons" / "bootstrap_test.csv").open(encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    if (
                        int(r["horizon_h"]) == horizon
                        and r["metric"] in LEVEL_CI_METRICS
                        and r["mode"] == bootstrap_mode(variant, r["metric"])
                        and r["versus"] == "persistence"
                    ):
                        out[r["metric"]] = AlertV3DeltaCI(
                            versus="persistence",
                            delta=float(r["delta"]),
                            ci_lo=float(r["ci_lo"]),
                            ci_hi=float(r["ci_hi"]),
                        )
    except (OSError, ValueError, KeyError):
        return {}
    return out


def _v3_model(horizon: int, model: str | None) -> str:
    if horizon not in V3_HORIZONS:
        raise HTTPException(422, HORIZON_ERROR)
    if model is None:
        return V3_DEFAULT_MODEL[horizon]
    if model not in V3_MODELS[horizon]:
        allowed = ", ".join(V3_MODELS[horizon])
        raise HTTPException(422, f"Tầm {horizon} giờ chỉ có mô hình: {allowed} (nhận '{model}')")
    return model


def _v3_model_label(model_version: str, horizon: int, family: str | None) -> str:
    if model_version == "v1_locked":
        return "Mô hình cũ (HistGB đã khóa)"
    if model_version == "v3_flip":
        return "Mô hình đổi trạng thái (HistGB)"
    return f"{FAMILY_VI.get(family or '', family or 'Mô hình')} 4 mức · {horizon} giờ"


def _switch(row: dict, prefix: str) -> SwitchBreakdown:
    def acc(n: int, ok: int) -> SwitchAccuracy:
        return SwitchAccuracy(n=n, correct=ok, accuracy=_ratio(ok, n))

    up = acc(row["n_up"], row[f"{prefix}_ok_up"])
    down = acc(row["n_down"], row[f"{prefix}_ok_down"])
    return SwitchBreakdown(
        up=up,
        down=down,
        all=acc(up.n + down.n, up.correct + down.correct),
        stay=acc(row["n_stay"], row[f"{prefix}_ok_stay"]),
    )


def _level_scores(cm: list[list[int]], brier: float | None) -> LevelScores:
    """Same formulas as src/classification/multi_horizon.py (per-class F1 = 0 when undefined)."""
    k = len(cm)
    n = sum(sum(r) for r in cm)
    rows = [sum(cm[i]) for i in range(k)]
    cols = [sum(cm[i][j] for i in range(k)) for j in range(k)]
    f1 = [(2 * cm[i][i] / (rows[i] + cols[i])) if rows[i] + cols[i] else 0.0 for i in range(k)]
    kappa = None
    if n:
        w = [[(i - j) ** 2 / (k - 1) ** 2 for j in range(k)] for i in range(k)]
        observed = sum(w[i][j] * cm[i][j] for i in range(k) for j in range(k))
        expected = sum(w[i][j] * rows[i] * cols[j] / n for i in range(k) for j in range(k))
        kappa = 1.0 - observed / expected if expected else None
    red = k - 1
    return LevelScores(
        level_names=LEVEL_NAMES_VI,
        confusion=cm,
        accuracy=_ratio(sum(cm[i][i] for i in range(k)), n),
        macro_f1=sum(f1) / k if k else None,
        kappa_qw=kappa,
        f1_per_level=f1,
        f1_red=f1[red],
        precision_red=_ratio(cm[red][red], cols[red]),
        recall_red=_ratio(cm[red][red], rows[red]),
        brier_red=brier,
    )


def _confusion_4x4(db: Session, model_version: str, horizon: int, split: str, pred_col: str) -> list[list[int]]:
    rows = fetch_all(
        db,
        f"""
        SELECT y_level, {pred_col} AS p, COUNT(*)::int AS n
        FROM {V3_MART}
        WHERE model_version = :model AND horizon_h = :horizon AND split = :split
        GROUP BY 1, 2
        """,
        {"model": model_version, "horizon": horizon, "split": split},
    )
    cm = [[0] * 4 for _ in range(4)]
    for r in rows:
        if r["y_level"] is not None and r["p"] is not None:
            cm[int(r["y_level"])][int(r["p"])] = int(r["n"])
    return cm


@router.get("/v3/summary", response_model=AlertV3Summary)
def alerts_v3_summary(
    db: Session = Depends(get_db),
    horizon: int = Query(1, description="Tầm báo (giờ): 1 hoặc 3, 6, …, 24"),
    model: str | None = Query(None, description="1 giờ: v1_locked | v3_flip (mặc định v3_flip)"),
    split: Literal["val", "test"] = Query("test"),
) -> AlertV3Summary:
    model_version = _v3_model(horizon, model)
    params = {"model": model_version, "horizon": horizon, "split": split}
    row = fetch_one(
        db,
        f"""
        SELECT
            COUNT(*)::int AS n,
            MAX(model_family) AS model_family,
            MAX(persistence_cut) AS persistence_cut,
            MAX(alert_cut) AS alert_cut,
            MAX(alert_cut) FILTER (WHERE s_t = 0) AS cut_below,
            MAX(alert_cut) FILTER (WHERE s_t = 1) AS cut_above,
            COUNT(*) FILTER (WHERE outcome = 'TP')::int AS m_tp,
            COUNT(*) FILTER (WHERE outcome = 'FP')::int AS m_fp,
            COUNT(*) FILTER (WHERE outcome = 'FN')::int AS m_fn,
            COUNT(*) FILTER (WHERE outcome = 'TN')::int AS m_tn,
            COUNT(*) FILTER (WHERE persistence_outcome = 'TP')::int AS p_tp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FP')::int AS p_fp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FN')::int AS p_fn,
            COUNT(*) FILTER (WHERE persistence_outcome = 'TN')::int AS p_tn,
            COUNT(*) FILTER (WHERE switch_direction = 'up')::int AS n_up,
            COUNT(*) FILTER (WHERE switch_direction = 'down')::int AS n_down,
            COUNT(*) FILTER (WHERE switch_direction = 'stay')::int AS n_stay,
            COUNT(*) FILTER (WHERE switch_direction = 'up' AND pred_alert = 1)::int AS m_ok_up,
            COUNT(*) FILTER (WHERE switch_direction = 'down' AND pred_alert = 0)::int AS m_ok_down,
            COUNT(*) FILTER (WHERE switch_direction = 'stay' AND pred_alert = y_alert)::int AS m_ok_stay,
            COUNT(*) FILTER (WHERE switch_direction = 'up' AND persistence_alert = 1)::int AS p_ok_up,
            COUNT(*) FILTER (WHERE switch_direction = 'down' AND persistence_alert = 0)::int AS p_ok_down,
            COUNT(*) FILTER (WHERE switch_direction = 'stay' AND persistence_alert = y_alert)::int AS p_ok_stay,
            AVG(POWER(p_level_3 - (y_level = 3)::int, 2)) AS brier_red
        FROM {V3_MART}
        WHERE model_version = :model AND horizon_h = :horizon AND split = :split
        """,
        params,
    )
    if not row or not row["n"]:
        raise EmptyMartError(
            f"{V3_MART} chưa có dữ liệu cho {model_version}, {horizon} giờ, tập {split}. "
            "Chạy scripts/load_alerts_v3.py rồi dbt run --select tag:v3_alerts."
        )

    stations = fetch_all(
        db,
        f"""
        SELECT
            station_key,
            MAX(station_name) AS station_name,
            COUNT(*) FILTER (WHERE y_alert = 1)::int AS positives,
            COUNT(*) FILTER (WHERE outcome = 'TP')::int AS m_tp,
            COUNT(*) FILTER (WHERE outcome = 'FP')::int AS m_fp,
            COUNT(*) FILTER (WHERE outcome = 'FN')::int AS m_fn,
            COUNT(*) FILTER (WHERE persistence_outcome = 'TP')::int AS p_tp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FP')::int AS p_fp,
            COUNT(*) FILTER (WHERE persistence_outcome = 'FN')::int AS p_fn
        FROM {V3_MART}
        WHERE model_version = :model AND horizon_h = :horizon AND split = :split
        GROUP BY station_key
        ORDER BY station_key
        """,
        params,
    )

    multi = horizon > 1
    model_levels = pers_levels = None
    if multi:
        model_levels = _level_scores(
            _confusion_4x4(db, model_version, horizon, split, "pred_level"), as_float(row["brier_red"])
        )
        pers_levels = _level_scores(_confusion_4x4(db, model_version, horizon, split, "persistence_level"), None)

    onsets = row["n_up"]
    pers_cut = as_float(row["persistence_cut"])
    is_flip = model_version == "v3_flip"
    tau_up = as_float(row["cut_below"]) if is_flip else None
    tau_down = (1.0 - float(row["cut_above"])) if is_flip and row["cut_above"] is not None else None
    cut_txt = f"{pers_cut:g}" if pers_cut is not None else "?"
    notes = [
        "Nhãn cảnh báo: PM2.5 tại giờ đích (t + tầm báo) ≥ 115 µg/m³. Tập kiểm tra 07–12/2016, chạy một lần.",
    ]
    if is_flip:
        notes.append(
            "Mô hình đổi trạng thái dự đoán khả năng PM2.5 đổi phía ngưỡng 115 so với giờ này; "
            "xác suất cảnh báo = P(đổi) khi đang dưới 115 và 1 − P(đổi) khi đang từ 115 trở lên."
        )
    if multi:
        notes.append(
            "Các mốc Xanh < 35, Vàng 35–75, Cam 75–115, Đỏ ≥ 115 vốn dành cho trung bình 24 giờ; "
            "ở đây áp cho từng giờ nên nhiễu hơn, không phải mức AQI chính thức."
        )
        notes.append(
            f"Persistence: mức tại giờ t giữ nguyên; cảnh báo khi PM2.5(t) ≥ {cut_txt} µg/m³ (ngưỡng chọn trên tập validation)."
        )
    pers_label = (
        f"Persistence: báo nếu giờ này ≥ {cut_txt}"
        if not multi
        else f"Persistence: giữ mức giờ t · báo khi PM2.5(t) ≥ {cut_txt}"
    )
    return AlertV3Summary(
        horizon_h=horizon,
        model_version=model_version,
        model_family=row["model_family"],
        model_label=_v3_model_label(model_version, horizon, row["model_family"]),
        split=split,
        n=row["n"],
        alert_threshold=V3_ALERT_THRESHOLD,
        alert_cut=None if is_flip else as_float(row["alert_cut"]),
        tau_up=tau_up,
        tau_down=tau_down,
        persistence_cut=pers_cut,
        model=AlertV3Side(
            label=_v3_model_label(model_version, horizon, row["model_family"]),
            binary=_matrix(row["m_tp"], row["m_fp"], row["m_fn"], row["m_tn"], onsets, row["m_ok_up"]),
            switch=_switch(row, "m"),
            levels=model_levels,
        ),
        persistence=AlertV3Side(
            label=pers_label,
            binary=_matrix(row["p_tp"], row["p_fp"], row["p_fn"], row["p_tn"], onsets, row["p_ok_up"]),
            switch=_switch(row, "p"),
            levels=pers_levels,
        ),
        stations=[
            StationAlertMetrics(
                station_key=s["station_key"],
                station_name=s["station_name"],
                positives=s["positives"],
                f1_model=_f1(s["m_tp"], s["m_fp"], s["m_fn"]),
                f1_persistence=_f1(s["p_tp"], s["p_fp"], s["p_fn"]),
                recall_model=_ratio(s["m_tp"], s["m_tp"] + s["m_fn"]),
                recall_persistence=_ratio(s["p_tp"], s["p_tp"] + s["p_fn"]),
            )
            for s in stations
        ],
        notes=notes,
        delta_ci=_v3_delta_ci(model_version, horizon, split),
    )


@router.get("/v3/timeline", response_model=AlertV3Timeline)
def alerts_v3_timeline(
    db: Session = Depends(get_db),
    station: int = Query(4, description="station_key"),
    horizon: int = Query(1, description="Tầm báo (giờ): 1 hoặc 3, 6, …, 24"),
    start: date | None = Query(None, description="Ngày đầu, theo giờ đích (t + tầm báo)"),
    end: date | None = Query(None, description="Ngày cuối, theo giờ đích (t + tầm báo)"),
    model: str | None = Query(None, description="1 giờ: v1_locked | v3_flip (mặc định v3_flip)"),
) -> AlertV3Timeline:
    model_version = _v3_model(horizon, model)
    bounds = fetch_one(
        db,
        f"""
        SELECT MIN(target_time_local)::date AS min_day, MAX(target_time_local)::date AS max_day,
               MAX(model_family) AS model_family, MAX(persistence_cut) AS persistence_cut
        FROM {V3_MART}
        WHERE model_version = :model AND horizon_h = :horizon AND split = 'test'
        """,
        {"model": model_version, "horizon": horizon},
    )
    if not bounds or bounds["min_day"] is None:
        raise EmptyMartError(
            f"{V3_MART} chưa có dữ liệu cho {model_version}, {horizon} giờ. "
            "Chạy scripts/load_alerts_v3.py rồi dbt run --select tag:v3_alerts."
        )
    data_min, data_max = bounds["min_day"], bounds["max_day"]
    stop = min(end or data_max, data_max)
    begin = max(start or (stop - timedelta(days=6)), data_min)
    if begin > stop:
        begin = stop
    rows = fetch_all(
        db,
        f"""
        SELECT m.event_time_local, m.target_time_local, m.station_name,
               m.pm25_ug_m3, m.y_pm25_target, m.current_level, m.y_level, m.pred_level,
               m.p_level_0, m.p_level_1, m.p_level_2, m.p_level_3,
               m.p_alert, m.alert_cut, m.y_alert, m.pred_alert, m.outcome,
               m.persistence_alert, m.persistence_outcome, m.switch_direction,
               e.station_key IS NOT NULL AS has_explanation
        FROM {V3_MART} AS m
        LEFT JOIN {V3_EXPLAIN_MART} AS e
          ON m.model_version = 'v3_horizons'
         AND e.station_key = m.station_key
         AND e.event_time_local = m.event_time_local
         AND e.horizon_h = m.horizon_h
         AND e.group_rank = 1
        WHERE m.station_key = :station
          AND m.model_version = :model
          AND m.horizon_h = :horizon
          AND m.split = 'test'
          AND m.target_time_local >= :begin
          AND m.target_time_local < :stop_excl
        ORDER BY m.target_time_local
        """,
        {
            "station": station,
            "model": model_version,
            "horizon": horizon,
            "begin": begin,
            "stop_excl": stop + timedelta(days=1),
        },
    )
    series = [
        AlertV3Point(
            origin_time=r["event_time_local"],
            target_time=r["target_time_local"],
            pm25_at_origin=as_float(r["pm25_ug_m3"]),
            pm25_target=as_float(r["y_pm25_target"]),
            current_level=int(r["current_level"]),
            y_level=r["y_level"],
            pred_level=r["pred_level"],
            p_level=(
                [float(r[f"p_level_{k}"]) for k in range(4)] if r["p_level_0"] is not None else None
            ),
            p_alert=as_float(r["p_alert"]),
            alert_cut=as_float(r["alert_cut"]),
            y_alert=int(r["y_alert"]),
            pred_alert=int(r["pred_alert"]),
            outcome=r["outcome"],
            persistence_alert=int(r["persistence_alert"]),
            persistence_outcome=r["persistence_outcome"],
            switch_direction=r["switch_direction"],
            has_explanation=bool(r["has_explanation"]),
        )
        for r in rows
    ]
    return AlertV3Timeline(
        station_key=station,
        station_name=rows[0]["station_name"] if rows else None,
        horizon_h=horizon,
        model_version=model_version,
        model_label=_v3_model_label(model_version, horizon, bounds["model_family"]),
        date_from=begin,
        date_to=stop,
        data_min=data_min,
        data_max=data_max,
        alert_threshold=V3_ALERT_THRESHOLD,
        persistence_cut=as_float(bounds["persistence_cut"]),
        explained_hours=sum(1 for p in series if p.has_explanation),
        series=series,
    )


def _not_explained(
    station: int, time: datetime, horizon: int, message: str, base: dict | None = None
) -> JSONResponse:
    body = AlertV3Explanation(
        available=False,
        message=message,
        station_key=station,
        station_name=(base or {}).get("station_name"),
        origin_time=time,
        target_time=(base or {}).get("target_time_local"),
        horizon_h=horizon,
        model_version=(base or {}).get("model_version"),
        pm25_at_origin=as_float((base or {}).get("pm25_ug_m3")),
        pm25_target=as_float((base or {}).get("y_pm25_target")),
        y_level_vi=(base or {}).get("y_level_vi"),
        pred_level=(base or {}).get("pred_level"),
        pred_level_vi=(base or {}).get("pred_level_vi"),
        p_red=as_float((base or {}).get("p_level_3")),
        p_ge_cam=None,
        target=None,
        target_label_vi=None,
        p_target=None,
        summary_vi=None,
        groups=[],
    )
    # 404 = "no precomputed explanation for this hour"; `detail` carries the same message.
    return JSONResponse(status_code=404, content={"detail": message, **body.model_dump(mode="json")})


@router.get(
    "/v3/explain",
    response_model=AlertV3Explanation,
    responses={404: {"description": "Giờ này không có giải thích tính sẵn (body cùng dạng, available = false)"}},
)
def alerts_v3_explain(
    db: Session = Depends(get_db),
    station: int = Query(..., description="station_key"),
    time: datetime = Query(..., description="Giờ gốc t (giờ địa phương), ví dụ 2016-12-01T20:00"),
    horizon: int = Query(..., description="Tầm báo (giờ): 3, 6, …, 24"),
):
    time = time.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    if horizon not in V3_HORIZONS:
        raise HTTPException(422, HORIZON_ERROR)
    if horizon == 1:
        return _not_explained(
            station, time, horizon,
            "Tầm 1 giờ không có giải thích từng giờ; giải thích chỉ tính sẵn cho tầm 3 đến 24 giờ.",
        )
    groups = fetch_all(
        db,
        f"""
        SELECT station_name, target_time_local, model_version, pred_level, pred_level_vi,
               p_red, p_ge_cam, target, p_target, summary_vi,
               group_code, group_vi, group_rank, contribution_pp, p_target_if_typical, sentence_vi
        FROM {V3_EXPLAIN_MART}
        WHERE station_key = :station AND event_time_local = :time AND horizon_h = :horizon
        ORDER BY group_rank
        """,
        {"station": station, "time": time, "horizon": horizon},
    )
    base = fetch_one(
        db,
        f"""
        SELECT station_name, target_time_local, model_version, split, pm25_ug_m3, y_pm25_target,
               y_level_vi, pred_level, pred_level_vi, pred_level_raw, p_level_3
        FROM {V3_MART}
        WHERE station_key = :station AND event_time_local = :time AND horizon_h = :horizon
          AND model_version = 'v3_horizons'
        """,
        {"station": station, "time": time, "horizon": horizon},
    )
    if not groups:
        when = time.strftime("%d/%m/%Y %H:%M")
        if base is None:
            msg = f"Không có dự báo {horizon} giờ cho trạm này lúc {when} (ngoài dữ liệu hoặc thiếu số đo)."
        elif base["split"] != "test":
            msg = (
                f"Giờ {when} thuộc tập validation; giải thích chỉ tính sẵn cho tập kiểm tra 07–12/2016."
            )
        elif base["pred_level_raw"] is not None and base["pred_level_raw"] != base["pred_level"]:
            raw_vi = LEVEL_NAMES_VI[int(base["pred_level_raw"])]
            msg = (
                f"Lúc {when} dải màu (đã làm mượt) báo mức {base['pred_level_vi']} cho {horizon} giờ tới; "
                f"mô hình riêng của tầm này báo {raw_vi}. Giải thích chỉ tính sẵn cho các giờ mô hình "
                "riêng báo Cam hoặc Đỏ."
            )
        else:
            msg = (
                f"Lúc {when} mô hình báo mức {base['pred_level_vi']} cho {horizon} giờ tới. "
                "Giải thích chỉ tính sẵn cho các giờ được báo Cam hoặc Đỏ."
            )
        return _not_explained(station, time, horizon, msg, base)

    first = groups[0]
    return AlertV3Explanation(
        available=True,
        message=None,
        station_key=station,
        station_name=first["station_name"],
        origin_time=time,
        target_time=first["target_time_local"],
        horizon_h=horizon,
        model_version=first["model_version"],
        pm25_at_origin=as_float(base["pm25_ug_m3"]) if base else None,
        pm25_target=as_float(base["y_pm25_target"]) if base else None,
        y_level_vi=base["y_level_vi"] if base else None,
        pred_level=first["pred_level"],
        pred_level_vi=first["pred_level_vi"],
        p_red=as_float(first["p_red"]),
        p_ge_cam=as_float(first["p_ge_cam"]),
        target=first["target"],
        target_label_vi=TARGET_VI.get(first["target"], first["target"]),
        p_target=as_float(first["p_target"]),
        summary_vi=first["summary_vi"],
        groups=[
            AlertV3ExplainGroup(
                group_code=g["group_code"],
                group_vi=g["group_vi"],
                rank=int(g["group_rank"]),
                contribution_pp=float(g["contribution_pp"]),
                p_target_if_typical=float(g["p_target_if_typical"]),
                sentence_vi=g["sentence_vi"],
            )
            for g in groups
        ],
    )


def _opt_float(v: str | None) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


@router.get("/v3/horizon-curve", response_model=AlertV3HorizonCurve)
def alerts_v3_horizon_curve() -> AlertV3HorizonCurve:
    folder = artifacts_path() / "classification_v3" / "horizons"
    try:
        with (folder / "horizon_curve.csv").open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
    except OSError as exc:
        raise EmptyMartError(
            "Chưa có artifacts/classification_v3/horizons/horizon_curve.csv — chạy scripts/run_horizon_curve.py"
        ) from exc
    try:
        summary = json.loads((folder / "horizon_curve_summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        summary = {}

    points = []
    for r in rows:
        if r["mode"] not in CURVE_MODES:
            continue
        assumed = r["mode"] == CURVE_MODE_ASSUMED
        points.append(
            HorizonCurvePoint(
                horizon_h=int(r["horizon_h"]),
                mode=r["mode"],
                mode_label_vi=r.get("mode_label_vi") or r["mode"],
                line_label_vi=CURVE_LINE_LABEL_VI[r["mode"]],
                assumed=assumed,
                model=r["model"],
                model_label_vi=FAMILY_VI.get(r["model"], r["model"]),
                model_test_f1=_opt_float(r.get("model_test_f1")),
                best_baseline=r["best_baseline"],
                best_baseline_label_vi=BASELINE_VI.get(r["best_baseline"], r["best_baseline"]),
                best_baseline_cut=_opt_float(r.get("best_baseline_cut")),
                best_baseline_test_f1=_opt_float(r.get("best_baseline_test_f1")),
                gap=_opt_float(r.get("gap")),
                gap_ci_lo=_opt_float(r.get("gap_ci_lo")),
                gap_ci_hi=_opt_float(r.get("gap_ci_hi")),
                gap_positive=str(r.get("gap_positive")).strip().lower() == "true",
            )
        )
    order = {m: i for i, m in enumerate(CURVE_MODES)}
    points.sort(key=lambda p: (order[p.mode], p.horizon_h))
    as_dicts = [p.model_dump() for p in points]
    present = [m for m in CURVE_MODES if any(p.mode == m for p in points)]
    product = product_curve_mode(_v3_lock(), present)
    lines = [
        HorizonCurveLine(
            mode=m,
            label_vi=CURVE_LINE_LABEL_VI[m],
            assumed=m == CURVE_MODE_ASSUMED,
            product=m == product,
            gap_end_horizon=gap_end(as_dicts, m),
        )
        for m in present
    ]
    # Same rule as GAP_END_RULE, on the line the strip uses.
    end = gap_end(as_dicts, product)
    line = [p for p in points if p.mode == product]
    # Horizons past the end whose lower bound is above 0 again: the edge is not sharp.
    after = [p.horizon_h for p in line if end is not None and p.horizon_h > end and p.gap_positive]
    edge_note = (
        [
            f"{CURVE_LINE_LABEL_VI[product]}: sau {end} giờ, cận dưới lại trên 0 ở {', '.join(str(h) for h in after)} "
            "giờ: ranh giới không sắc nét (mỗi tầm có khoảng tin cậy riêng). Luật dừng giữ nguyên: tầm đầu tiên có "
            "cận dưới ≤ 0."
        ]
        if after
        else []
    )
    sentinel_note = (
        [
            "Trạm gác ngoài Bắc Kinh là thời tiết tái phân tích ERA5 (Open-Meteo) tại 7 điểm cách 110–555 km, "
            "đọc đúng giờ t. ERA5 đồng hoá quan trắc trong cửa sổ 12 giờ nên giá trị lúc t đã ngấm một phần "
            "quan trắc sau t: phần hơn nhờ trạm gác là mức trần cho bản chạy thời gian thực."
        ]
        if any(m == "causal_sentinel" for m in present)
        else []
    )
    return AlertV3HorizonCurve(
        metric="F1 cảnh báo nhị phân (PM2.5(t+h) ≥ 115), tập kiểm tra 07–12/2016",
        gap_end_horizon=end,
        gap_end_horizon_assumed=gap_end(as_dicts, CURVE_MODE_ASSUMED),
        gap_end_sentence_vi=summary.get("gap_end_sentence_vi") or "muốn xa hơn cần dự báo thời tiết",
        product_mode=product,
        rule_vi=(
            "Chênh lệch = F1 mô hình − F1 mốc so sánh mạnh nhất (chọn trên validation). Tầm báo dừng "
            "ở h đầu tiên có cận dưới khoảng tin cậy 95% (bootstrap khối 5 ngày) ≤ 0."
        ),
        horizons=sorted({p.horizon_h for p in points}),
        lines=lines,
        points=points,
        notes=[
            "Đường 'giả định' (perfect-prog) dùng thời tiết thật tại t+h cộng nhiễu — dữ liệu không ai có "
            "được lúc t; chỉ là mức trần tham chiếu, không phải kết quả thật.",
            "F1 nhị phân ở tầm 1, 3, 6 giờ đã có ở bản cũ, chỉ để tham chiếu; cái mới là dải 4 mức "
            "cho cả ngày tới (+3 … +24 giờ).",
            *sentinel_note,
            "Chưa có đường (B) dùng dự báo thời tiết lưu trữ (không có dữ liệu dự báo 2013–2016 trong repo).",
            *edge_note,
        ],
    )


# ---------------------------------------------------------------------------
# The whole next day for one station: +3 … +24 h, every 3 h (H3)
# ---------------------------------------------------------------------------
@router.get("/v3/next24", response_model=AlertV3Next24)
def alerts_v3_next24(
    db: Session = Depends(get_db),
    station: int = Query(4, description="station_key"),
    origin: datetime | None = Query(
        None, description="Giờ gốc t (giờ địa phương), ví dụ 2016-10-12T08:00; bỏ trống = giờ mặc định theo luật cố định"
    ),
) -> AlertV3Next24:
    bounds = fetch_one(
        db,
        f"""
        SELECT MIN(event_time_local) AS lo, MAX(event_time_local) AS hi
        FROM {V3_MART}
        WHERE model_version = 'v3_horizons' AND split = 'test' AND station_key = :station
        """,
        {"station": station},
    )
    if not bounds or bounds["lo"] is None:
        raise EmptyMartError(
            f"{V3_MART} chưa có dự báo cả ngày cho trạm {station}. "
            "Chạy scripts/load_alerts_v3.py rồi dbt run --select tag:v3_alerts."
        )
    is_default = origin is None
    if origin is None:
        # DEFAULT_ORIGIN_RULE_VI: a test origin with all 8 cells whose ACTUAL level changes at least
        # once over the next day; the median such origin by time. Predictions are never read here.
        qualifying = fetch_all(
            db,
            f"""
            SELECT event_time_local
            FROM {V3_MART}
            WHERE model_version = 'v3_horizons' AND split = 'test' AND station_key = :station
            GROUP BY event_time_local
            HAVING COUNT(*) = :n_cells AND COUNT(DISTINCT y_level) >= 2
            """,
            {"station": station, "n_cells": len(STRIP_HORIZONS)},
        )
        origin = default_origin(r["event_time_local"] for r in qualifying) or bounds["lo"]
    origin = origin.replace(tzinfo=None, minute=0, second=0, microsecond=0)

    rows = fetch_all(
        db,
        f"""
        SELECT m.horizon_h, m.station_name, m.split, m.pm25_ug_m3, m.current_level, m.current_level_vi,
               m.target_time_local, m.pred_level, m.pred_level_raw, m.y_level, m.y_pm25_target,
               m.p_level_0, m.p_level_1, m.p_level_2, m.p_level_3,
               EXISTS (
                   SELECT 1 FROM {V3_EXPLAIN_MART} AS e
                   WHERE e.station_key = m.station_key AND e.event_time_local = m.event_time_local
                     AND e.horizon_h = m.horizon_h
               ) AS has_explanation
        FROM {V3_MART} AS m
        WHERE m.model_version = 'v3_horizons' AND m.station_key = :station AND m.event_time_local = :origin
        ORDER BY m.horizon_h
        """,
        {"station": station, "origin": origin},
    )
    first = rows[0] if rows else {}
    if not rows:
        name = fetch_one(
            db,
            f"SELECT MAX(station_name) AS station_name FROM {V3_MART} WHERE station_key = :station",
            {"station": station},
        )
        first = {"station_name": (name or {}).get("station_name")}
    cells = []
    for c in strip_cells(rows):
        cells.append(
            Next24Cell(
                **c,
                pred_level_vi=LEVEL_NAMES_VI[c["pred_level"]] if c.get("pred_level") is not None else None,
                y_level_vi=LEVEL_NAMES_VI[c["y_level"]] if c.get("y_level") is not None else None,
            )
        )
    return AlertV3Next24(
        station_key=station,
        station_name=first.get("station_name"),
        origin_time=origin,
        origin_is_default=is_default,
        default_rule_vi=DEFAULT_ORIGIN_RULE_VI,
        split=first.get("split"),
        pm25_at_origin=as_float(first.get("pm25_ug_m3")),
        current_level=first.get("current_level"),
        current_level_vi=first.get("current_level_vi"),
        display_variant=display_variant(_v3_lock()),
        data_min=bounds["lo"],
        data_max=bounds["hi"],
        cells=cells,
    )


@router.get("/v3/horizons", response_model=AlertV3Horizons)
def alerts_v3_horizons(
    db: Session = Depends(get_db),
    split: Literal["val", "test"] = Query("test"),
) -> AlertV3Horizons:
    """Model vs persistence at every strip horizon, for one chart (same formulas as /v3/summary)."""
    rows = fetch_all(
        db,
        f"""
        SELECT horizon_h, y_level, pred_level, persistence_level, COUNT(*)::int AS n
        FROM {V3_MART}
        WHERE model_version = 'v3_horizons' AND split = :split
        GROUP BY 1, 2, 3, 4
        """,
        {"split": split},
    )
    if not rows:
        raise EmptyMartError(
            f"{V3_MART} chưa có dữ liệu v3_horizons cho tập {split}. "
            "Chạy scripts/load_alerts_v3.py rồi dbt run --select tag:v3_alerts."
        )
    families = {
        int(r["horizon_h"]): r["model_family"]
        for r in fetch_all(
            db,
            f"SELECT horizon_h, MAX(model_family) AS model_family FROM {V3_MART} "
            "WHERE model_version = 'v3_horizons' GROUP BY 1",
        )
    }
    lock = _v3_lock()
    variant = display_variant(lock)
    counts = per_horizon_counts(rows)
    out = []
    for h in STRIP_HORIZONS:
        d = counts.get(h)
        if d is None:
            continue
        out.append(
            HorizonScore(
                horizon_h=h,
                model_family=families.get(h),
                model_label=_v3_model_label("v3_horizons", h, families.get(h)),
                n=d["n"],
                model=_level_scores(d["cm_model"], None),
                persistence=_level_scores(d["cm_persistence"], None),
                n_change=d["n_change"],
                share_change=d["share_change"],
                acc_change_model=d["acc_change_model"],
                acc_change_persistence=d["acc_change_persistence"],
                acc_stay_model=d["acc_stay_model"],
                acc_stay_persistence=d["acc_stay_persistence"],
                delta_ci=_v3_delta_ci("v3_horizons", h, split),
            )
        )
    means = (lock.get("strip") or {}).get("val_macro_f1_mean") or {}
    return AlertV3Horizons(
        split=split,
        display_variant=variant,
        smoothing_rule_vi=(
            "Bản làm mượt lấy trung bình xác suất từng mức với hai tầm kề bên (cùng trạm, cùng giờ gốc). "
            "Web dùng bản có macro-F1 trung bình trên tập validation cao hơn; bằng nhau thì dùng bản thô."
        ),
        val_macro_f1_mean={k: float(v) for k, v in means.items()},
        feature_set=str(lock.get("feature_set") or "base"),
        feature_set_val_macro_f1_mean=_sentinel_decision_means(),
        **_sentinel_lag_check(),
        horizons=out,
    )


def _sentinel_lag_check() -> dict[str, Any]:
    """Share of the validation macro-F1 gain left when the sentinel data are k hours old
    (scripts/check_h3_sentinel_lag.py); empty when the check has not run."""
    try:
        data = json.loads(
            (
                artifacts_path() / "classification_v3" / "horizons" / "sentinel_ablation" / "val_lag_sensitivity_h24.json"
            ).read_text(encoding="utf-8")
        )
        shares = {
            str(k): float(v["share_of_lag0_macro_f1_gain"])
            for k, v in (data.get("lags") or {}).items()
            if int(k) > 0 and "share_of_lag0_macro_f1_gain" in v
        }
        return {"sentinel_lag_horizon_h": int(data["horizon_h"]), "sentinel_lag_gain_share": shares}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _sentinel_decision_means() -> dict[str, float]:
    """Mean validation macro-F1 over the 8 horizons, without / with the sentinel group
    (horizons/sentinel_ablation/decision.json); {} when the ablation has not run."""
    try:
        data = json.loads(
            (artifacts_path() / "classification_v3" / "horizons" / "sentinel_ablation" / "decision.json").read_text(
                encoding="utf-8"
            )
        )
        return {str(k): float(v) for k, v in (data.get("val_macro_f1_mean") or {}).items()}
    except (OSError, ValueError, AttributeError):
        return {}

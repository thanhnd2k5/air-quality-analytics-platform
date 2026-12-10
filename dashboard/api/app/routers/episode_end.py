"""H3b: expected hours until a PM2.5 episode ends (plan v3 §5b).

/api/alerts/v3/episode_end          one station-hour, from mart.mart_episode_end_v3
/api/alerts/v3/episode_end/summary  headline scores vs the Kaplan–Meier baseline, from
                                    artifacts/classification_v3/episode_end/metrics.json
"""

import json
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.artifacts import artifacts_path
from app.coerce import as_float
from app.db import fetch_one, get_db
from app.errors import EmptyMartError
from app.schemas.episode_end import (
    EpisodeEndAnswer,
    EpisodeEndImportance,
    EpisodeEndLevel,
    EpisodeEndMetric,
    EpisodeEndProb,
    EpisodeEndScores,
    EpisodeEndSummary,
)

router = APIRouter(prefix="/alerts/v3", tags=["alerts"])

MART = "mart.mart_episode_end_v3"
METRICS_FILE = ("classification_v3", "episode_end", "metrics.json")
HORIZON_COLS = (1, 2, 3, 6, 12, 24, 48)
EMPTY_HINT = (
    "Chạy scripts/run_episode_end.py --stage load rồi dbt run --select mart_episode_end_v3."
)


def _read_metrics() -> dict:
    path = artifacts_path().joinpath(*METRICS_FILE)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EmptyMartError(f"Chưa có {'/'.join(METRICS_FILE)}. {EMPTY_HINT}") from exc


def _int(v) -> int | None:
    return None if v is None else int(v)


@router.get("/episode_end", response_model=EpisodeEndAnswer)
def episode_end(
    db: Session = Depends(get_db),
    station: int = Query(..., description="station_key"),
    time: datetime = Query(..., description="Giờ t (giờ địa phương), ví dụ 2016-12-20T14:00"),
) -> EpisodeEndAnswer:
    time = time.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    meta = _read_metrics()
    base = {
        "station_key": station,
        "time": time,
        "threshold": float(meta["threshold"]),
        "min_hours": int(meta["min_hours"]),
        "max_horizon_h": int(meta["max_horizon_h"]),
    }
    bounds = fetch_one(
        db,
        f"SELECT MIN(event_time_local) AS lo, MAX(event_time_local) AS hi FROM {MART}",
    )
    if not bounds or bounds["lo"] is None:
        raise EmptyMartError(f"{MART} chưa có dữ liệu. {EMPTY_HINT}")
    row = fetch_one(
        db,
        f"SELECT * FROM {MART} WHERE station_key = :station AND event_time_local = :time",
        {"station": station, "time": time},
    )
    thr = base["threshold"]
    if row is None:
        period = meta.get("test_period") or [str(bounds["lo"]), str(bounds["hi"])]
        lo, hi = (datetime.fromisoformat(v) for v in period)
        if time < lo or time > hi:
            return EpisodeEndAnswer(
                status="outside_data",
                in_episode=False,
                message=(
                    f"Chỉ có dự kiến cho tập kiểm tra ({lo:%d/%m/%Y} – {hi:%d/%m/%Y})."
                ),
                **base,
            )
        return EpisodeEndAnswer(
            status="not_in_episode",
            in_episode=False,
            message=f"Giờ này trạm không ở trong đợt ô nhiễm (PM2.5 dưới {thr:.0f} hoặc thiếu số đo).",
            **base,
        )
    common = {
        **base,
        "station_name": row["station_name"],
        "model_version": row["model_version"],
        "model_label": meta.get("model_label"),
        "pm25_used": as_float(row["pm25_used"]),
        "pm25_observed": as_float(row["pm25_observed"]),
        "substituted": bool(row["substituted"]),
        "hours_so_far": int(row["hours_so_far"]),
    }
    if not row["in_episode"]:
        return EpisodeEndAnswer(
            status="run_too_short",
            in_episode=False,
            message=(
                f"PM2.5 ≥ {thr:.0f} mới {int(row['hours_so_far'])} giờ liền; "
                f"đủ {base['min_hours']} giờ mới tính là một đợt."
            ),
            **common,
        )
    return EpisodeEndAnswer(
        status="in_episode",
        in_episode=True,
        message="Trạm đang trong đợt ô nhiễm.",
        **common,
        episode_start=row["episode_start"],
        pred_median_h=_int(row["pred_median_h"]),
        pred_lo_h=_int(row["pred_lo_h"]),
        pred_hi_h=_int(row["pred_hi_h"]),
        pred_median_beyond=row["pred_median_beyond"],
        pred_hi_beyond=row["pred_hi_beyond"],
        km_median_h=_int(row["km_median_h"]),
        km_median_beyond=row["km_median_beyond"],
        p_ended=[
            EpisodeEndProb(horizon_h=h, p_ended=float(row[f"p_end_{h}h"]))
            for h in HORIZON_COLS
            if row.get(f"p_end_{h}h") is not None
        ],
        reason_group=row["reason_group"],
        reason_group_vi=row["reason_group_vi"],
        reason_vi=row["reason_vi"],
        reason_contribution_h=as_float(row["reason_contribution_h"]),
        actual_remaining_h=_int(row["actual_remaining_h"]),
        censored=bool(row["censored"]),
        censor_reason=row["censor_reason"],
        known_ongoing_h=_int(row["known_ongoing_h"]),
    )


def _metric(block: dict, name: str) -> EpisodeEndMetric:
    m = block.get(name) or {}
    ci = m.get("ci") or [None, None]
    return EpisodeEndMetric(point=m.get("point"), ci_lo=ci[0], ci_hi=ci[1])


def _scores(block: dict) -> EpisodeEndScores:
    return EpisodeEndScores(
        **{
            k: _metric(block, k)
            for k in ("c_index", "brier_6h", "brier_12h", "brier_24h", "median_abs_error_h", "within_3h")
        }
    )


def _level(level: dict, model: str) -> EpisodeEndLevel:
    return EpisodeEndLevel(
        unit=level["unit"],
        n_episodes=int(level["n_units"]),
        n_hours=int(level["n_rows"]),
        model=_scores(level["models"][model]),
        km=_scores(level["models"]["km"]),
        model_minus_km=_scores(level["differences"][f"{model}_minus_km"]),
    )


@router.get("/episode_end/summary", response_model=EpisodeEndSummary)
def episode_end_summary() -> EpisodeEndSummary:
    meta = _read_metrics()
    model = meta["main_model"]
    test = meta["test"]
    importance = [
        EpisodeEndImportance(
            group=r["group"], group_vi=r["group_vi"], drop_mean=float(r["drop_mean"]), share=float(r["share"])
        )
        for r in meta.get("importance_val", [])
    ]
    top = max(importance, key=lambda r: r.share, default=None)
    return EpisodeEndSummary(
        model_version=meta["model_version"],
        model_label=meta["model_label"],
        split="test",
        threshold=float(meta["threshold"]),
        min_hours=int(meta["min_hours"]),
        max_horizon_h=int(meta["max_horizon_h"]),
        within_hours=int(meta["within_hours"]),
        station=_level(test["station"], model),
        city=_level(test["city"], model),
        importance=importance,
        top_group_vi=top.group_vi if top else None,
    )

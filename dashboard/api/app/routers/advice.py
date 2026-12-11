"""Lời khuyên theo nhóm người + khung giờ an toàn ngày mai. Reads JSON written by
scripts/run_advice.py into artifacts/advice; no database access."""

import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from app.artifacts import artifacts_path
from app.schemas.advice import AdviceGroups, AdviceSafeHours

router = APIRouter(prefix="/advice", tags=["advice"])

GROUPS = "advice/groups.json"
STATION_KEYS = tuple(range(1, 13))
STATION_FILES = tuple(f"advice/safe_hours/station_{k:02d}.json" for k in STATION_KEYS)
FILES = (GROUPS, *STATION_FILES)


@lru_cache(maxsize=16)
def _load(path: str, mtime_ns: int) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read(rel: str) -> dict:
    path = artifacts_path() / rel
    try:
        st = path.stat()
    except OSError:
        raise HTTPException(status_code=404, detail=f"Chưa có {rel}: chạy scripts/run_advice.py --stage all.")
    return _load(str(path), st.st_mtime_ns)


def _station_key(station: str) -> int:
    s = station.strip()
    if s.isdigit() and int(s) in STATION_KEYS:
        return int(s)
    for ref in _read(GROUPS)["stations"]:
        if ref["station_name"].lower() == s.lower():
            return int(ref["station_key"])
    raise HTTPException(status_code=422, detail=f"Không có trạm '{station}'.")


@router.get("/groups", response_model=AdviceGroups)
def advice_groups() -> AdviceGroups:
    """Group definitions, validation cut-offs, test scores with 95% CIs, safe-window scores vs
    the simple baselines, advice text and sources."""
    return AdviceGroups(**_read(GROUPS))


@router.get("/safe-hours", response_model=AdviceSafeHours)
def advice_safe_hours(
    station: str = Query("4", description="station_key or name"),
    date: str | None = Query(None, description="the day the slots cover, YYYY-MM-DD (test period); default: fixed rule"),
) -> AdviceSafeHours:
    """Tomorrow's eight 3-hour slots from the 21:00 bulletin of the evening before, for all groups."""
    key = _station_key(station)
    data = _read(f"advice/safe_hours/station_{key:02d}.json")
    days = data["days"]
    wanted = (date or data.get("default_date") or days[0]["date"]).strip()[:10]
    day = next((d for d in days if d["date"] == wanted), None)
    if day is None:
        raise HTTPException(
            status_code=404,
            detail=f"Không có bản tin cho {data['station_name']} ngày {wanted} "
            f"(tập kiểm tra {days[0]['date']} … {days[-1]['date']}; có ngày thiếu dự báo).",
        )
    return AdviceSafeHours(
        station_key=data["station_key"],
        station_name=data["station_name"],
        decision_hour=data["decision_hour"],
        date=day["date"],
        issued_at=day["issued_at"],
        pm25_at_issue=day.get("pm25_at_issue"),
        is_default=date is None,
        default_rule_vi=data["default_rule_vi"],
        first_date=days[0]["date"],
        last_date=days[-1]["date"],
        slots=day["slots"],
        groups=day["groups"],
    )

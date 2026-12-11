"""Người gác dữ liệu (guardian on top of the H1 monitor). Reads JSON written by
scripts/run_guardian.py into artifacts/quality/guardian; no database access."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.artifacts import artifacts_path
from app.schemas.guardian import (
    GuardianFault,
    GuardianNotification,
    GuardianNotificationList,
    GuardianStation,
    GuardianWindow,
)

router = APIRouter(prefix="/quality/guardian", tags=["quality"])

NOTIFICATIONS = "quality/guardian/notifications.json"
WINDOW = "quality/guardian/window_20161218_21.json"
FILES = (NOTIFICATIONS, WINDOW)
LEVELS = ("Nghiêm trọng", "Đáng chú ý", "Theo dõi")
RANK = {lv: 3 - i for i, lv in enumerate(LEVELS)}

Scenario = Literal["real", "simulation"]


@lru_cache(maxsize=8)
def _load(path: str, mtime_ns: int) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read(rel: str) -> dict:
    path = artifacts_path() / rel
    try:
        st = path.stat()
    except OSError:
        raise HTTPException(status_code=404, detail=f"Chưa có {rel}: chạy scripts/run_guardian.py --stage all.")
    return _load(str(path), st.st_mtime_ns)


def _hour(value: str | None, *, end: bool) -> str | None:
    """'2016-12-20' or '2016-12-20T15:00' -> comparable ISO hour string."""
    if not value:
        return None
    v = value.strip().replace(" ", "T")
    if len(v) == 10:
        v += "T23:00:00" if end else "T00:00:00"
    elif len(v) == 13:
        v += ":00:00"
    elif len(v) == 16:
        v += ":00"
    return v


@router.get("/notifications", response_model=GuardianNotificationList)
def guardian_notifications(
    scenario: Scenario = Query("real"),
    start: str | None = Query(None, description="YYYY-MM-DD or YYYY-MM-DDTHH:MM, inclusive"),
    end: str | None = Query(None, description="inclusive"),
    station: str | None = Query(None, description="station_key or name"),
    severity: str | None = Query(None, description="minimum level: Nghiêm trọng | Đáng chú ý | Theo dõi"),
    exact: bool = Query(False, description="only that level instead of that level and above"),
    limit: int = Query(500, ge=1, le=5000),
) -> GuardianNotificationList:
    if severity and severity not in RANK:
        raise HTTPException(status_code=422, detail=f"severity phải là một trong {', '.join(LEVELS)}.")
    if scenario == "real":
        rows = _read(NOTIFICATIONS)["notifications"]
    else:
        rows = _read(WINDOW)["notifications"]["simulation"]
    lo, hi = _hour(start, end=False), _hour(end, end=True)
    sel = [
        r for r in rows
        if (lo is None or r["issued_at"] >= lo)
        and (hi is None or r["issued_at"] <= hi)
        and (station is None or str(r["station_key"]) == station or r["station_name"].lower() == station.lower())
    ]
    counts = {lv: sum(1 for r in sel if r["severity"] == lv) for lv in LEVELS}
    if severity:
        sel = [r for r in sel if (RANK[r["severity"]] == RANK[severity] if exact else RANK[r["severity"]] >= RANK[severity])]
    sel = sorted(sel, key=lambda r: (r["issued_at"], r["station_key"]), reverse=True)
    return GuardianNotificationList(
        scenario=scenario,
        total=len(sel),
        counts=counts,
        returned=min(len(sel), limit),
        notifications=[GuardianNotification(**r) for r in sel[:limit]],
    )


@router.get("/window", response_model=GuardianWindow)
def guardian_window(scenario: Scenario = Query("real")) -> GuardianWindow:
    """18-21/12/2016 for every station: reading, virtual station, alarms, old-model p raw vs substituted,
    and the notifications; with scenario=simulation the three injected faults and their outcome."""
    data = _read(WINDOW)
    sim = scenario == "simulation"
    return GuardianWindow(
        scenario=scenario,
        simulated=sim,
        label=data["simulation_label"] if sim else None,
        window_start=data["window"]["start"],
        window_end=data["window"]["end"],
        hours=data["hours"],
        stations=[
            GuardianStation(station_key=s["station_key"], station_name=s["station_name"], series=s[scenario])
            for s in data["stations"]
        ],
        notifications=[GuardianNotification(**r) for r in data["notifications"][scenario]],
        faults=[GuardianFault(**f) for f in data["faults"]] if sim else [],
    )

"""Data quality: what the warehouse holds, how clean it is, and how the last pipeline run went.

Counts come live from PostgreSQL. Reconciliation, the pipeline run summary and the dbt test
result are files written by scripts/run_all.py under artifacts/ (mounted read-only in Docker).
"""

import json
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.artifacts import artifacts_path
from app.coerce import as_float
from app.db import fetch_all, fetch_one, get_db
from app.errors import EmptyMartError
from app.schemas.quality import (
    AlarmHour,
    AlarmList,
    AlarmReason,
    AlarmSummary,
    AlarmTotals,
    ColumnMissing,
    DbtTests,
    LoadBatch,
    MonthAlarmCount,
    OtherStationSeries,
    PipelineRun,
    PipelineStep,
    QualitySummary,
    ReasonCount,
    Reconcile,
    ReconcileSide,
    SourceCount,
    StationAlarmCount,
    StatusCount,
    VirtualPoint,
    VirtualSeries,
    WarehouseCounts,
)

router = APIRouter(prefix="/quality", tags=["quality"])

KEEP_NULL = "Giữ NULL + cờ, không nội suy"
FILL_OM = "Lấp từ Open-Meteo (ERA5)"

# (fact column, label, kind, *_source column or None, treatment) — see docs/DATA_PREPROCESSING.md.
COLUMNS: list[tuple[str, str, str, str | None, str]] = [
    ("pm25_ug_m3", "PM2.5", "Chất ô nhiễm", None, KEEP_NULL),
    ("pm10_ug_m3", "PM10", "Chất ô nhiễm", None, KEEP_NULL),
    ("so2_ug_m3", "SO₂", "Chất ô nhiễm", None, KEEP_NULL),
    ("no2_ug_m3", "NO₂", "Chất ô nhiễm", None, KEEP_NULL),
    ("co_ug_m3", "CO", "Chất ô nhiễm", None, KEEP_NULL),
    ("o3_ug_m3", "O₃", "Chất ô nhiễm", None, KEEP_NULL),
    ("temperature_c", "Nhiệt độ", "Thời tiết", "temperature_source", FILL_OM),
    ("pressure_hpa", "Áp suất", "Thời tiết", "pressure_source", FILL_OM),
    ("dew_point_c", "Điểm sương", "Thời tiết", "dew_point_source", FILL_OM),
    ("rain_mm", "Lượng mưa", "Thời tiết", "rain_source", FILL_OM),
    ("wind_speed_m_s", "Tốc độ gió", "Thời tiết", "wind_speed_source", FILL_OM),
    ("wind_direction", "Hướng gió", "Thời tiết", "wind_direction_source", f"{FILL_OM}; còn thiếu → UNKNOWN"),
]

DATASET_VI = {
    "air_quality_hourly": "Chất lượng không khí (UCI)",
    "weather_openmeteo_hourly": "Thời tiết (Open-Meteo)",
    "station_reference": "Danh mục trạm",
}


# The artifact files this endpoint reads, relative to the artifacts directory.
RECONCILE = "staging/reconcile.json"
LAST_RUN = "run_all/run_summary.json"
LAST_FULL_RUN = "run_all/run_summary_full.json"
DBT_TEST_LOG = "run_all/logs/dbt_test.log"
# Người gác dữ liệu (routers/guardian.py) reads these; listed here so the response cache drops them on rewrite.
GUARDIAN_FILES = ("quality/guardian/notifications.json", "quality/guardian/window_20161218_21.json")
# Lời khuyên theo nhóm (routers/advice.py) reads these; same reason.
ADVICE_FILES = ("advice/groups.json", *(f"advice/safe_hours/station_{k:02d}.json" for k in range(1, 13)))
# Khuyến nghị (routers/recommendations.py), same reason.
RECOMMENDATION_FILES = ("recommendations/recommendations.json",)


def artifacts_fingerprint() -> str:
    """Size + mtime of those files, so the response cache drops /quality when a run rewrites them."""
    parts = []
    for rel in (RECONCILE, LAST_RUN, LAST_FULL_RUN, DBT_TEST_LOG, *GUARDIAN_FILES, *RECOMMENDATION_FILES):
        try:
            st = (artifacts_path() / rel).stat()
            parts.append(f"{rel}:{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append(f"{rel}:-")
    return "|".join(parts)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _run(summary: dict | None) -> PipelineRun | None:
    if not summary:
        return None
    opts = summary.get("options") or {}
    if opts.get("from_step"):
        scope = f"từ bước {opts['from_step']}"
    elif opts.get("only"):
        scope = f"chỉ {opts['only']}"
    else:
        scope = "toàn bộ"
    return PipelineRun(
        ok=bool(summary.get("ok")),
        finished_at=summary.get("finished_at"),
        total_seconds=summary.get("total_seconds"),
        scope=scope,
        steps=[
            PipelineStep(step=s["step"], status=s.get("status", "?"), seconds=s.get("seconds"), error=s.get("error"))
            for s in summary.get("steps", [])
        ],
    )


def _reconcile(data: dict | None) -> Reconcile | None:
    if not data:
        return None
    sides = [
        ReconcileSide(
            dataset=DATASET_VI.get(name, name),
            source_rows=data[name].get("source_row_count"),
            target_rows=data[name].get("target_row_count"),
            stations=data[name].get("station_count"),
        )
        for name in ("air_quality_hourly", "weather_openmeteo_hourly")
        if isinstance(data.get(name), dict)
    ]
    return Reconcile(ok=bool(data.get("ok")), errors=[str(e) for e in data.get("errors", [])], datasets=sides)


def _dbt_tests(log: Path) -> DbtTests | None:
    try:
        text = log.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    found = re.findall(r"PASS=(\d+) WARN=\d+ ERROR=(\d+) SKIP=\d+ TOTAL=(\d+)", text)
    if not found:
        return None
    passed, errors, total = (int(x) for x in found[-1])
    finished = datetime.fromtimestamp(log.stat().st_mtime, tz=timezone.utc)
    return DbtTests(passed=passed, errors=errors, total=total, finished_at=finished)


@router.get("/summary", response_model=QualitySummary)
def quality_summary(db: Session = Depends(get_db)) -> QualitySummary:
    missing_sql = ",\n".join(
        f"COUNT(*) FILTER (WHERE {col} IS NULL) AS miss_{col}"
        + (f", COUNT(*) FILTER (WHERE {src} = 'openmeteo') AS fill_{col}" if src else "")
        for col, _label, _kind, src, _t in COLUMNS
    )
    fact = fetch_one(
        db,
        f"""
        SELECT
            COUNT(*) AS fact_rows,
            COUNT(DISTINCT (station_key, event_time_local)) AS distinct_keys,
            COUNT(DISTINCT station_key) AS stations,
            MIN(event_time_local) AS first_hour,
            MAX(event_time_local) AS last_hour,
            {missing_sql}
        FROM dwh.fact_air_quality_hourly
        """,
    ) or {}
    status_counts = fetch_all(
        db,
        """
        SELECT data_quality_status AS status, COUNT(*) AS rows
        FROM dwh.fact_air_quality_hourly
        GROUP BY 1
        ORDER BY 2 DESC
        """,
    )
    sources = fetch_all(
        db,
        """
        SELECT source_system, COUNT(*) AS rows
        FROM staging.air_quality_hourly
        GROUP BY 1
        ORDER BY 2 DESC
        """,
    )
    loads = fetch_all(
        db,
        """
        SELECT dataset, COUNT(*) AS files, SUM(row_count) AS rows, MAX(loaded_at) AS last_loaded_at
        FROM staging.load_registry
        GROUP BY 1
        ORDER BY SUM(row_count) DESC, 1
        """,
    )

    columns = []
    for col, label, kind, src, treatment in COLUMNS:
        remaining = int(fact.get(f"miss_{col}") or 0)
        filled = int(fact.get(f"fill_{col}") or 0) if src else 0
        columns.append(
            ColumnMissing(
                column=col,
                label=label,
                kind=kind,
                missing_at_source=remaining + filled,
                filled=filled,
                remaining=remaining,
                treatment=treatment,
            )
        )

    art = artifacts_path()
    return QualitySummary(
        warehouse=WarehouseCounts(
            fact_rows=int(fact.get("fact_rows") or 0),
            distinct_keys=int(fact.get("distinct_keys") or 0),
            stations=int(fact.get("stations") or 0),
            first_hour=fact.get("first_hour"),
            last_hour=fact.get("last_hour"),
        ),
        status_counts=[StatusCount(status=r["status"] or "—", rows=int(r["rows"])) for r in status_counts],
        sources=[SourceCount(source_system=r["source_system"] or "—", rows=int(r["rows"])) for r in sources],
        loads=[
            LoadBatch(
                dataset=DATASET_VI.get(r["dataset"], r["dataset"]),
                files=int(r["files"]),
                rows=int(r["rows"] or 0),
                last_loaded_at=r["last_loaded_at"],
            )
            for r in loads
        ],
        columns=columns,
        reconcile=_reconcile(_read_json(art / RECONCILE)),
        last_run=_run(_read_json(art / LAST_RUN)),
        last_full_run=_run(_read_json(art / LAST_FULL_RUN)),
        dbt_tests=_dbt_tests(art / DBT_TEST_LOG),
    )


# --- H1 station-quality monitor (plan v3 §3.6) ------------------------------------------------
# Reads the tag:v3_quality dbt models: dwh.fact_quality_alarm, dwh.dim_alarm_reason and the
# materialized view mart.v_air_quality_hourly_audited. Published PM2.5 is never changed: the
# monitor's flags, the virtual station and pm25_used sit beside it.

Mode = Literal["causal", "offline"]
T = TypeVar("T")

# Ca minh hoạ mặc định (plan §0.3): Wanshouxigong, 20/12/2016, một ngày mỗi bên.
VIRTUAL_DEFAULT_STATION = "Wanshouxigong"
VIRTUAL_DEFAULT_START = datetime(2016, 12, 19, 0, 0)
VIRTUAL_DEFAULT_HOURS = 72
VIRTUAL_MAX_HOURS = 24 * 31  # window cap: 12 stations × 744 hours at most per call

NOT_LOADED = (
    "Chưa có dữ liệu giám sát trạm đo (H1). Chạy: python scripts/run_quality_monitor.py --stage load, "
    "rồi dbt seed/run --select tag:v3_quality."
)


def _quality_models(db: Session, fn: Callable[[], T]) -> T:
    """Run fn; a missing quality table (database built without the H1 step) becomes a 503."""
    try:
        return fn()
    except ProgrammingError as exc:
        if "does not exist" not in str(exc.orig):
            raise
        db.rollback()
        raise EmptyMartError(NOT_LOADED) from exc


def _station(db: Session, station: str | None) -> tuple[int, str] | None:
    """station = key (\"12\") or name (\"Wanshouxigong\", any case); None = all stations."""
    if station is None or not station.strip():
        return None
    value = station.strip()
    if value.isdigit():
        row = fetch_one(
            db,
            "SELECT station_key, station_name FROM dwh.dim_station WHERE station_key = :key",
            {"key": int(value)},
        )
    else:
        row = fetch_one(
            db,
            "SELECT station_key, station_name FROM dwh.dim_station WHERE lower(station_name) = lower(:name)",
            {"name": value},
        )
    if not row:
        raise HTTPException(status_code=404, detail=f"Không có trạm '{value}'.")
    return int(row["station_key"]), str(row["station_name"])


def _bound(value: str | None, *, end: bool) -> datetime | None:
    """'2016-12-20' or '2016-12-20T15:00'. A bare date as end means the whole day."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            return datetime.combine(day, time(23, 59, 59)) if end else datetime.combine(day, time(0, 0))
        return datetime.fromisoformat(text.replace("Z", "")).replace(tzinfo=None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Thời điểm không hợp lệ: '{value}'.") from exc


def _reason_codes(db: Session, reason: str | None) -> list[str]:
    if reason is None or not reason.strip():
        return []
    codes = [c.strip().upper() for c in reason.split(",") if c.strip()]
    known = {r["reason_code"] for r in fetch_all(db, "SELECT reason_code FROM dwh.dim_alarm_reason")}
    unknown = [c for c in codes if c not in known]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Mã lý do không có: {', '.join(unknown)}.")
    return codes


def _split_reasons(value: str | None) -> list[str]:
    return value.split(",") if value else []


@router.get("/alarms", response_model=AlarmList)
def quality_alarms(
    db: Session = Depends(get_db),
    station: str | None = Query(None, description="station_key or station name; empty = all"),
    start: str | None = Query(None, description="YYYY-MM-DD or YYYY-MM-DDTHH:MM (inclusive)"),
    end: str | None = Query(None, description="YYYY-MM-DD (whole day) or YYYY-MM-DDTHH:MM (inclusive)"),
    mode: Mode = Query("causal"),
    reason: str | None = Query(None, description="comma-separated reason codes, e.g. SPIKE_DROP,SPIKE_UP"),
    include_soft: bool = Query(False, description="also list hours with only the soft PM25_GT_PM10 flag"),
    sort: Literal["time", "abs_z"] = Query("time"),
    limit: int = Query(200, ge=1, le=2000),
) -> AlarmList:
    """Flagged station-hours with the reason names, z, the reading and the virtual station."""

    def run() -> AlarmList:
        st = _station(db, station)
        lo, hi = _bound(start, end=False), _bound(end, end=True)
        codes = _reason_codes(db, reason)
        params: dict = {"mode": mode, "limit": limit}
        filters = ["a.mode = :mode"]
        if not include_soft:
            filters.append("a.is_alarm")
        if st:
            filters.append("a.station_key = :station_key")
            params["station_key"] = st[0]
        if lo:
            filters.append("a.event_time_local >= :lo")
            params["lo"] = lo
        if hi:
            filters.append("a.event_time_local <= :hi")
            params["hi"] = hi
        if codes:
            filters.append("a.reason_code = ANY(:codes)")
            params["codes"] = codes
        where = " AND ".join(filters)
        order = (
            "abs(max(a.z)) DESC NULLS LAST, a.event_time_local DESC"
            if sort == "abs_z"
            else "a.event_time_local DESC, a.station_key"
        )
        total = fetch_one(
            db,
            f"SELECT COUNT(DISTINCT (a.station_key, a.event_time_local))::int AS n "
            f"FROM dwh.fact_quality_alarm AS a WHERE {where}",
            params,
        )
        rows = fetch_all(
            db,
            f"""
            SELECT
                a.station_key,
                s.station_name,
                a.event_time_local,
                a.mode,
                array_agg(a.reason_code ORDER BY r.sort_order) AS reason_codes,
                array_agg(r.reason_name_vi ORDER BY r.sort_order) AS reason_names,
                bool_or(a.is_alarm) AS is_alarm,
                max(a.alarm_episode_id) AS alarm_episode_id,
                max(a.observed_pm25) AS observed_pm25,
                max(a.virtual_pm25) AS virtual_pm25,
                max(a.z) AS z
            FROM dwh.fact_quality_alarm AS a
            INNER JOIN dwh.dim_station AS s ON s.station_key = a.station_key
            INNER JOIN dwh.dim_alarm_reason AS r ON r.reason_code = a.reason_code
            WHERE {where}
            GROUP BY a.station_key, s.station_name, a.event_time_local, a.mode
            ORDER BY {order}
            LIMIT :limit
            """,
            params,
        )
        return AlarmList(
            mode=mode,
            station_key=st[0] if st else None,
            start=lo,
            end=hi,
            reason_codes=codes,
            include_soft=include_soft,
            sort=sort,
            total=int((total or {}).get("n") or 0),
            rows=[
                AlarmHour(
                    station_key=int(r["station_key"]),
                    station_name=r["station_name"],
                    event_time_local=r["event_time_local"],
                    mode=r["mode"],
                    reason_codes=list(r["reason_codes"]),
                    reason_names=list(r["reason_names"]),
                    is_alarm=bool(r["is_alarm"]),
                    alarm_episode_id=r["alarm_episode_id"],
                    observed_pm25=as_float(r["observed_pm25"]),
                    virtual_pm25=as_float(r["virtual_pm25"]),
                    z=as_float(r["z"]),
                )
                for r in rows
            ],
        )

    return _quality_models(db, run)


@router.get("/alarms/summary", response_model=AlarmSummary)
def quality_alarms_summary(db: Session = Depends(get_db), mode: Mode = Query("causal")) -> AlarmSummary:
    """Counts by station × month × reason (plus 'ALL' = union of alarms), by reason, by station, totals."""

    def run() -> AlarmSummary:
        params = {"mode": mode}
        reasons = fetch_all(
            db,
            """
            SELECT reason_code, reason_name_vi, reason_description_vi, is_alarm, sort_order
            FROM dwh.dim_alarm_reason
            ORDER BY sort_order, reason_code
            """,
        )
        bounds = fetch_one(
            db,
            "SELECT MIN(event_time_local) AS first_hour, MAX(event_time_local) AS last_hour "
            "FROM mart.v_air_quality_hourly_audited",
        ) or {}
        totals = fetch_one(
            db,
            """
            SELECT
                (COUNT(*) FILTER (WHERE is_alarm))::int AS alarm_rows,
                (COUNT(DISTINCT (station_key, event_time_local)) FILTER (WHERE is_alarm))::int AS alarm_station_hours,
                (COUNT(DISTINCT alarm_episode_id) FILTER (WHERE is_alarm))::int AS alarm_episodes,
                (COUNT(DISTINCT (station_key, event_time_local)) FILTER (WHERE NOT is_alarm))::int
                    AS soft_station_hours,
                (COUNT(DISTINCT station_key) FILTER (WHERE is_alarm))::int AS stations_with_alarm
            FROM dwh.fact_quality_alarm
            WHERE mode = :mode
            """,
            params,
        ) or {}
        by_reason = fetch_all(
            db,
            """
            SELECT reason_code,
                   COUNT(*)::int AS flag_hours,
                   (COUNT(DISTINCT alarm_episode_id) FILTER (WHERE is_alarm))::int AS episodes
            FROM dwh.fact_quality_alarm
            WHERE mode = :mode
            GROUP BY reason_code
            """,
            params,
        )
        by_station = fetch_all(
            db,
            """
            SELECT s.station_key, s.station_name,
                   (COUNT(DISTINCT a.event_time_local) FILTER (WHERE a.is_alarm))::int AS alarm_station_hours,
                   (COUNT(DISTINCT a.alarm_episode_id) FILTER (WHERE a.is_alarm))::int AS alarm_episodes,
                   (COUNT(DISTINCT a.event_time_local) FILTER (WHERE NOT a.is_alarm))::int AS soft_station_hours
            FROM dwh.dim_station AS s
            LEFT JOIN dwh.fact_quality_alarm AS a
                ON a.station_key = s.station_key AND a.mode = :mode
            GROUP BY s.station_key, s.station_name
            ORDER BY s.station_key
            """,
            params,
        )
        months = fetch_all(
            db,
            """
            SELECT station_key,
                   extract(year FROM event_time_local)::int AS year,
                   extract(month FROM event_time_local)::int AS month,
                   reason_code,
                   COUNT(*)::int AS flag_hours,
                   (COUNT(DISTINCT alarm_episode_id) FILTER (WHERE is_alarm))::int AS episodes
            FROM dwh.fact_quality_alarm
            WHERE mode = :mode
            GROUP BY 1, 2, 3, 4
            UNION ALL
            SELECT station_key,
                   extract(year FROM event_time_local)::int,
                   extract(month FROM event_time_local)::int,
                   'ALL',
                   COUNT(DISTINCT event_time_local)::int,
                   COUNT(DISTINCT alarm_episode_id)::int
            FROM dwh.fact_quality_alarm
            WHERE mode = :mode AND is_alarm
            GROUP BY 1, 2, 3
            ORDER BY 1, 2, 3, 4
            """,
            params,
        )
        return AlarmSummary(
            mode=mode,
            first_hour=bounds.get("first_hour"),
            last_hour=bounds.get("last_hour"),
            reasons=[AlarmReason(**r) for r in reasons],
            totals=AlarmTotals(
                alarm_rows=int(totals.get("alarm_rows") or 0),
                alarm_station_hours=int(totals.get("alarm_station_hours") or 0),
                alarm_episodes=int(totals.get("alarm_episodes") or 0),
                soft_station_hours=int(totals.get("soft_station_hours") or 0),
                stations_with_alarm=int(totals.get("stations_with_alarm") or 0),
            ),
            by_reason=[ReasonCount(**r) for r in by_reason],
            by_station=[StationAlarmCount(**r) for r in by_station],
            months=[MonthAlarmCount(**r) for r in months],
        )

    return _quality_models(db, run)


@router.get("/virtual", response_model=VirtualSeries)
def quality_virtual(
    db: Session = Depends(get_db),
    station: str | None = Query(None, description="station_key or name; default Wanshouxigong"),
    start: str | None = Query(None, description="YYYY-MM-DD or YYYY-MM-DDTHH:MM; default 2016-12-19"),
    end: str | None = Query(None, description="inclusive; default start + 71 h; window capped at 744 h"),
    others: bool = Query(True, description="also return the other stations' readings (faint lines)"),
) -> VirtualSeries:
    """Observed vs virtual station for one station, with the alarm marks; window capped at 31 days."""

    def run() -> VirtualSeries:
        st = _station(db, station or VIRTUAL_DEFAULT_STATION)
        assert st is not None
        lo, hi = _bound(start, end=False), _bound(end, end=True)
        span = timedelta(hours=VIRTUAL_DEFAULT_HOURS - 1)
        if lo is None and hi is None:
            lo, hi = VIRTUAL_DEFAULT_START, VIRTUAL_DEFAULT_START + span
        elif lo is None:
            lo = hi - span
        elif hi is None:
            hi = lo + span
        if hi < lo:
            raise HTTPException(status_code=422, detail="end phải sau start.")
        cap = timedelta(hours=VIRTUAL_MAX_HOURS - 1)
        truncated = hi - lo > cap
        if truncated:
            hi = lo + cap
        params: dict = {"lo": lo, "hi": hi, "station_key": st[0]}
        station_filter = "" if others else "AND v.station_key = :station_key"
        rows = fetch_all(
            db,
            f"""
            SELECT v.station_key, s.station_name, v.event_time_local,
                   v.pm25_ug_m3, v.virtual_pm25, v.quality_z, v.pm25_used,
                   v.causal_alarm, v.causal_reasons, v.offline_alarm, v.offline_reasons,
                   v.pm25_gt_pm10_soft, v.data_quality_status
            FROM mart.v_air_quality_hourly_audited AS v
            INNER JOIN dwh.dim_station AS s ON s.station_key = v.station_key
            WHERE v.event_time_local BETWEEN :lo AND :hi {station_filter}
            ORDER BY v.station_key, v.event_time_local
            """,
            params,
        )
        own = [r for r in rows if int(r["station_key"]) == st[0]]
        hours = [r["event_time_local"] for r in own]
        by_station: dict[int, tuple[str, dict]] = {}
        for r in rows:
            key = int(r["station_key"])
            if key != st[0]:
                by_station.setdefault(key, (r["station_name"], {}))[1][r["event_time_local"]] = as_float(r["pm25_ug_m3"])
        return VirtualSeries(
            station_key=st[0],
            station_name=st[1],
            start=lo,
            end=hi,
            max_hours=VIRTUAL_MAX_HOURS,
            truncated=truncated,
            causal_alarm_hours=sum(1 for r in own if r["causal_alarm"]),
            offline_alarm_hours=sum(1 for r in own if r["offline_alarm"]),
            points=[
                VirtualPoint(
                    event_time_local=r["event_time_local"],
                    observed_pm25=as_float(r["pm25_ug_m3"]),
                    virtual_pm25=as_float(r["virtual_pm25"]),
                    z=as_float(r["quality_z"]),
                    pm25_used=as_float(r["pm25_used"]),
                    causal_alarm=bool(r["causal_alarm"]),
                    causal_reasons=_split_reasons(r["causal_reasons"]),
                    offline_alarm=bool(r["offline_alarm"]),
                    offline_reasons=_split_reasons(r["offline_reasons"]),
                    pm25_gt_pm10=bool(r["pm25_gt_pm10_soft"]),
                    data_quality_status=r["data_quality_status"],
                )
                for r in own
            ],
            others=[
                OtherStationSeries(
                    station_key=key,
                    station_name=name,
                    observed_pm25=[values.get(t) for t in hours],
                )
                for key, (name, values) in sorted(by_station.items())
            ],
        )

    return _quality_models(db, run)

"""Guardian step C: one fixed-template Vietnamese notification per causal alarm episode.

No language model: every sentence is a template filled with fields that H1 and
step B already computed (station, hour, reading, virtual station, the other 11
stations' range, detector, level, old-model probability raw vs substituted).
When the level rises later in the same episode a "Nâng mức" follow-up is
issued at that hour. A notification is issued at the hour it is about, so a
replay can show it without reading ahead (the episode end is stored for
tables only).
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from src.quality.severity import (
    CRITICAL,
    DETECTOR_VI,
    GUARDIAN_OUT,
    LEVEL_RANK,
    LEVELS,
    NOTABLE,
    SEVERITY_PARQUET,
    WATCH,
)

NOTIFICATIONS_PARQUET = GUARDIAN_OUT / "notifications.parquet"
NOTIFICATIONS_JSON = GUARDIAN_OUT / "notifications.json"

ACTION = {
    CRITICAL: "Tạm dùng số ước lượng",
    NOTABLE: "Kiểm tra máy",
    WATCH: "Theo dõi thêm",
}

NOTE_COLUMNS = [
    "notification_id", "scenario", "kind", "issued_at", "station_key", "station_name", "episode_id",
    "episode_start", "episode_end", "episode_hours", "observed_pm25", "virtual_pm25", "pm25_used",
    "others_min_pm25", "others_max_pm25", "detectors", "detectors_vi", "severity", "severity_rank",
    "p_raw", "p_sub", "delta_p", "has_model_row", "action", "title", "message", "fault_id",
]


def _num(v) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)) or pd.isna(v):
        return "—"
    return f"{float(v):,.0f}".replace(",", ".")


def _pct(v) -> str:
    if v is None or pd.isna(v):
        return "—"
    return f"{100 * float(v):.1f}%".replace(".", ",")


def hour_vi(ts) -> str:
    t = pd.Timestamp(ts)
    return f"{t:%H}:00 {t:%d/%m/%Y}"


def detectors_vi(codes: str) -> str:
    return ", ".join(DETECTOR_VI.get(c, c) for c in str(codes).split("+") if c)


def compose(row: dict, *, kind: str, episode_start) -> tuple[str, str]:
    """(title, message) from the fixed template."""
    sev = row["severity"]
    lead = f"Nâng mức lên {sev}" if kind == "escalation" else sev
    title = f"[{lead}] {row['station_name']} {hour_vi(row['event_time_local'])}"
    since = f" (máy báo lỗi từ {hour_vi(episode_start)})" if kind == "escalation" else ""
    parts = [
        f"{row['station_name']}, {hour_vi(row['event_time_local'])}{since}: "
        f"số đo {_num(row['observed_pm25'])} µg/m³, trạm ảo ước {_num(row['virtual_pm25'])} µg/m³ "
        f"(11 trạm khác: {_num(row['others_min_pm25'])}–{_num(row['others_max_pm25'])}).",
        f"Lý do: {detectors_vi(row['detectors'])}.",
    ]
    if pd.notna(row.get("p_raw")) and pd.notna(row.get("p_sub")):
        parts.append(
            f"Cảnh báo giờ tới: {_pct(row['p_raw'])} với số đo, {_pct(row['p_sub'])} khi dùng số ước lượng."
        )
    else:
        parts.append("Cảnh báo giờ tới: không chấm được (thiếu dòng đầu vào của mô hình).")
    parts.append(f"Mức: {sev}. Việc nên làm: {ACTION[sev]}.")
    return title, " ".join(parts)


def build_notifications(hours: pd.DataFrame, *, scenario: str = "real") -> pd.DataFrame:
    """Notifications from one row per flagged station-hour (step B columns).

    Needs: station_key, station_name, event_time_local, alarm_episode_id,
    detectors, observed_pm25, virtual_pm25, others_min_pm25, others_max_pm25,
    severity, p_raw, p_sub. Optional: pm25_used, has_model_row, fault_id.
    """
    if hours.empty:
        return pd.DataFrame(columns=NOTE_COLUMNS)
    h = hours.copy()
    h["event_time_local"] = pd.to_datetime(h["event_time_local"])
    h = h.sort_values(["station_key", "event_time_local"])
    rows = []
    for (key, ep), g in h.groupby(["station_key", "alarm_episode_id"], sort=False):
        g = g.sort_values("event_time_local")
        start, end = g["event_time_local"].iloc[0], g["event_time_local"].iloc[-1]
        best = 0
        for rec in g.to_dict("records"):
            rank = LEVEL_RANK[rec["severity"]]
            if best and rank <= best:
                continue
            kind = "new" if not best else "escalation"
            best = rank
            title, message = compose(rec, kind=kind, episode_start=start)
            p_raw, p_sub = rec.get("p_raw"), rec.get("p_sub")
            rows.append({
                "notification_id": f"{scenario}-{ep}-{rec['event_time_local']:%Y%m%d%H}",
                "scenario": scenario,
                "kind": kind,
                "issued_at": rec["event_time_local"],
                "station_key": int(key),
                "station_name": rec["station_name"],
                "episode_id": str(ep),
                "episode_start": start,
                "episode_end": end,
                "episode_hours": int(len(g)),
                "observed_pm25": rec["observed_pm25"],
                "virtual_pm25": rec["virtual_pm25"],
                "pm25_used": rec.get("pm25_used", rec["virtual_pm25"]),
                "others_min_pm25": rec["others_min_pm25"],
                "others_max_pm25": rec["others_max_pm25"],
                "detectors": rec["detectors"],
                "detectors_vi": detectors_vi(rec["detectors"]),
                "severity": rec["severity"],
                "severity_rank": rank,
                "p_raw": p_raw,
                "p_sub": p_sub,
                "delta_p": (p_sub - p_raw) if pd.notna(p_raw) and pd.notna(p_sub) else np.nan,
                "has_model_row": bool(rec.get("has_model_row", pd.notna(p_raw))),
                "action": ACTION[rec["severity"]],
                "title": title,
                "message": message,
                "fault_id": "" if pd.isna(rec.get("fault_id", "")) else str(rec.get("fault_id", "")),
            })
    out = pd.DataFrame(rows, columns=NOTE_COLUMNS)
    return out.sort_values(["issued_at", "station_key", "kind"]).reset_index(drop=True)


def notifications_records(notes: pd.DataFrame) -> list[dict]:
    """JSON-ready rows (ISO hours, floats rounded, NaN -> None) for the dashboard API."""
    out = []
    for rec in notes.to_dict("records"):
        r = {}
        for k, v in rec.items():
            if isinstance(v, pd.Timestamp):
                r[k] = v.strftime("%Y-%m-%dT%H:%M:%S")
            elif isinstance(v, (float, np.floating)):
                r[k] = None if not np.isfinite(v) else round(float(v), 4 if k in ("p_raw", "p_sub", "delta_p") else 1)
            elif isinstance(v, (np.integer,)):
                r[k] = int(v)
            elif isinstance(v, (np.bool_,)):
                r[k] = bool(v)
            else:
                r[k] = v
        out.append(r)
    return out


def write_json(path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def run_notify(log) -> dict:
    sev = pd.read_parquet(SEVERITY_PARQUET)
    notes = build_notifications(sev, scenario="real")
    notes.to_parquet(NOTIFICATIONS_PARQUET, index=False)
    write_json(NOTIFICATIONS_JSON, {"scenario": "real", "source": "artifacts/quality/guardian/notifications.parquet",
                                    "notifications": notifications_records(notes)})
    log(f"notifications: {len(notes)} ({int((notes['kind'] == 'escalation').sum())} escalations)")
    return {
        "episodes": int(sev["alarm_episode_id"].nunique()),
        "notifications": int(len(notes)),
        "new": int((notes["kind"] == "new").sum()),
        "escalations": int((notes["kind"] == "escalation").sum()),
        "by_level": {lv: int((notes["severity"] == lv).sum()) for lv in LEVELS},
        "by_level_new_only": {lv: int(((notes["severity"] == lv) & (notes["kind"] == "new")).sum()) for lv in LEVELS},
        "by_action": notes["action"].value_counts().to_dict(),
    }

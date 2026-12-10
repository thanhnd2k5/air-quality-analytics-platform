#!/usr/bin/env python3
"""Reconcile the H1 station-quality models with artifacts/quality/ (plan v3 §3.5).

Compares, from the published dbt models (not staging):
    dwh.fact_quality_alarm            rows per mode × reason, alarm rows / station-hours /
                                      episodes per mode  vs flags.parquet and quality_report.json
    mart.mart_station_quality_daily   sum(flag_hours) per mode × reason and per station × year
                                      vs flags.parquet
    mart.v_air_quality_hourly_audited rows, causal / offline alarm hours, substituted hours,
                                      observed hours  vs virtual_series.parquet
    dwh.dim_alarm_reason              codes, names, is_alarm  vs dim_alarm_reason.csv
    the 2016-12-20 15:00 Wanshouxigong hour  vs case_20161220.csv

Writes artifacts/quality/mart_quality_checks.json and exits 1 on any mismatch.
Run after: run_quality_monitor.py --stage load, then dbt seed/run --select tag:v3_quality.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from src.eda.db import fetch_dicts  # noqa: E402
from src.quality.persist import FLAGS_PATH, REPORT_PATH, VIRTUAL_PATH  # noqa: E402

QDIR = ROOT / "artifacts" / "quality"
REASON_CSV = QDIR / "dim_alarm_reason.csv"
CASE_CSV = QDIR / "case_20161220.csv"
OUT = QDIR / "mart_quality_checks.json"
CASE_STATION = "Wanshouxigong"
CASE_HOUR = "2016-12-20 15:00:00"


class Checks:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def eq(self, name: str, got, expected) -> None:
        ok = got == expected
        self.items.append({"check": name, "ok": ok, "warehouse": got, "artifact": expected})

    def close(self, name: str, got: float | None, expected: float | None, tol: float) -> None:
        ok = got is not None and expected is not None and abs(float(got) - float(expected)) <= tol
        self.items.append({"check": name, "ok": ok, "warehouse": got, "artifact": expected, "tolerance": tol})

    @property
    def issues(self) -> list[str]:
        return [f"{c['check']}: warehouse={c['warehouse']} artifact={c['artifact']}" for c in self.items if not c["ok"]]


def _counts(rows: list[dict], *keys: str, value: str = "n") -> dict[str, int]:
    return {"|".join(str(r[k]) for k in keys): int(r[value]) for r in rows}


def main() -> int:
    c = Checks()
    flags = pd.read_parquet(FLAGS_PATH)
    vser = pd.read_parquet(VIRTUAL_PATH)
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))["flags"]
    alarms = flags[flags["is_alarm"]]

    # --- dwh.fact_quality_alarm -------------------------------------------------------------
    fact_by_md = _counts(
        fetch_dicts("select mode, reason_code, count(*)::bigint as n from dwh.fact_quality_alarm group by 1, 2"),
        "mode", "reason_code",
    )
    art_by_md = {f"{m}|{d}": int(n) for (m, d), n in flags.groupby(["mode", "detector"]).size().items()}
    c.eq("fact rows", sum(fact_by_md.values()), len(flags))
    c.eq("fact rows = report flags_parquet_rows", sum(fact_by_md.values()), int(report["flags_parquet_rows"]))
    c.eq("fact rows by mode|reason", fact_by_md, art_by_md)
    c.eq("fact rows by mode|reason = report", fact_by_md, {k: int(v) for k, v in report["flags_rows_by_mode_detector"].items()})

    per_mode = fetch_dicts(
        """
        select mode,
               (count(*) filter (where is_alarm))::bigint as alarm_rows,
               (count(distinct (station_key, event_time_local)) filter (where is_alarm))::bigint as alarm_hours,
               (count(distinct alarm_episode_id) filter (where is_alarm))::bigint as episodes,
               (count(*) filter (where not is_alarm))::bigint as soft_rows
        from dwh.fact_quality_alarm
        group by mode
        """
    )
    for col, section in (
        ("alarm_rows", "alarm_rows_by_mode"),
        ("alarm_hours", "alarm_station_hours_by_mode"),
        ("episodes", "alarm_episodes_by_mode"),
        ("soft_rows", "soft_rows_by_mode"),
    ):
        c.eq(f"fact {col} by mode = report {section}", _counts(per_mode, "mode", value=col),
             {k: int(v) for k, v in report[section].items()})
    c.eq(
        "fact alarm episodes by mode = flags.parquet",
        _counts(per_mode, "mode", value="episodes"),
        {m: int(n) for m, n in alarms.groupby("mode")["alarm_episode_id"].nunique().items()},
    )

    # --- mart.mart_station_quality_daily ----------------------------------------------------
    mart_by_md = _counts(
        fetch_dicts(
            "select mode, reason_code, sum(flag_hours)::bigint as n from mart.mart_station_quality_daily group by 1, 2"
        ),
        "mode", "reason_code",
    )
    c.eq("daily mart flag_hours by mode|reason", mart_by_md, art_by_md)
    mart_station_year = _counts(
        fetch_dicts(
            """
            select station_key, year, sum(flag_hours)::bigint as n
            from mart.mart_station_quality_daily
            where mode = 'causal' and is_alarm
            group by 1, 2
            """
        ),
        "station_key", "year",
    )
    causal = alarms[alarms["mode"] == "causal"]
    art_station_year = {
        f"{k}|{y}": int(n)
        for (k, y), n in causal.groupby([causal["station_key"], causal["event_time_local"].dt.year]).size().items()
    }
    c.eq("daily mart causal alarm rows by station|year", mart_station_year, art_station_year)

    # --- mart.v_air_quality_hourly_audited ---------------------------------------------------
    view = fetch_dicts(
        """
        select count(*)::bigint as n_rows,
               count(virtual_pm25)::bigint as n_virtual,
               count(pm25_ug_m3)::bigint as n_observed,
               (count(*) filter (where causal_alarm))::bigint as causal_hours,
               (count(*) filter (where offline_alarm))::bigint as offline_hours,
               (count(*) filter (where causal_alarm and pm25_used = virtual_pm25))::bigint as substituted,
               sum(pm25_used::double precision) as pm25_used_sum
        from mart.v_air_quality_hourly_audited
        """
    )[0]
    c.eq("audited view rows", int(view["n_rows"]), len(vser))
    c.eq("audited view rows with a virtual value", int(view["n_virtual"]), int(vser["virtual_pm25"].notna().sum()))
    c.eq("audited view observed hours", int(view["n_observed"]), int(report["observed_station_hours"]))
    c.eq("audited view causal alarm hours", int(view["causal_hours"]), int(vser["alarm_causal"].sum()))
    c.eq("audited view offline alarm hours", int(view["offline_hours"]), int(vser["alarm_offline"].sum()))
    c.eq("audited view substituted hours", int(view["substituted"]), int(report["substituted_station_hours_causal"]))
    art_sum = float(vser["pm25_used"].astype("float64").sum())
    c.close("audited view sum(pm25_used)", float(view["pm25_used_sum"]), art_sum, tol=1e-6 * abs(art_sum))

    # --- dwh.dim_alarm_reason ----------------------------------------------------------------
    dim = fetch_dicts("select reason_code, reason_name_vi, reason_description_vi, is_alarm from dwh.dim_alarm_reason")
    art_dim = pd.read_csv(REASON_CSV)
    c.eq(
        "dim_alarm_reason",
        sorted((r["reason_code"], r["reason_name_vi"], r["reason_description_vi"], bool(r["is_alarm"])) for r in dim),
        sorted(
            (r.reason_code, r.reason_name_vi, r.reason_description_vi, str(r.is_alarm).lower() == "true")
            for r in art_dim.itertuples(index=False)
        ),
    )

    # --- case 2016-12-20 15:00, Wanshouxigong (illustration) ---------------------------------
    case = pd.read_csv(CASE_CSV)
    row = case[(case["station_name"] == CASE_STATION) & (case["event_time_local"] == CASE_HOUR)].iloc[0]
    got = fetch_dicts(
        """
        select a.pm25_ug_m3, a.virtual_pm25, a.quality_z, a.causal_reasons, a.offline_reasons, a.pm25_used
        from mart.v_air_quality_hourly_audited as a
        inner join dwh.dim_station as s on s.station_key = a.station_key
        where s.station_name = %(station)s and a.event_time_local = %(hour)s
        """,
        {"station": CASE_STATION, "hour": CASE_HOUR},
    )
    if got:
        g = got[0]
        c.eq("case 2016-12-20 15:00 reading", float(g["pm25_ug_m3"]), float(row["observed_pm25"]))
        c.close("case 2016-12-20 15:00 virtual", float(g["virtual_pm25"]), float(row["virtual_pm25"]), tol=0.05)
        c.close("case 2016-12-20 15:00 z", float(g["quality_z"]), float(row["z"]), tol=0.005)
        c.eq("case 2016-12-20 15:00 causal reasons", g["causal_reasons"], row["causal_reasons"])
        c.eq("case 2016-12-20 15:00 offline reasons", g["offline_reasons"], row["offline_reasons"])
        c.close("case 2016-12-20 15:00 pm25_used", float(g["pm25_used"]), float(row["pm25_used_causal"]), tol=0.05)
    else:
        c.eq("case 2016-12-20 15:00 row present", False, True)

    report_out = {"ok": not c.issues, "checks": c.items, "issues": c.issues}
    OUT.write_text(json.dumps(report_out, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(OUT), "ok": report_out["ok"], "checks": len(c.items), "issues": c.issues},
                     ensure_ascii=False))
    return 0 if report_out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""H1 quality monitor: virtual station, detectors, fault injection, evaluation.

Stages (plan §3.7):
    fit       compare virtual-station candidates on val, save the winner,
              apply THRESHOLD_RULE on clean val -> threshold_selection.json
    flag      score the real 2013-03..2017-02 panel with FROZEN_THRESHOLDS:
              flags.parquet, virtual_series.parquet, flags_summary.csv, case, figures
    inject    seeded fault injection into test (2016 H2) -> injection_log.csv
    evaluate  detection metrics, downstream alert impact, clean-label sensitivity
    load      TRUNCATE + COPY flags.parquet, virtual_series.parquet and the
              quality_report.json totals into staging.station_quality_*_raw
              (src/quality/persist.py); dbt builds the tag:v3_quality models
    all       fit is NOT included; runs flag, inject, evaluate

Reads the UCI CSVs and the locked feature matrix. Does not touch the old
model lock, predictions.parquet or the warehouse (the 2016-12-20 case reads
data_quality_status read-only when the database is reachable).

Example:
    python scripts/run_quality_monitor.py --stage fit
    python scripts/run_quality_monitor.py --stage all
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.quality import constants as C  # noqa: E402
from src.quality.monitor import (  # noqa: E402
    drift_variants_val,
    fit_virtual_station,
    save_virtual_station,
    score_panel,
    select_thresholds,
)
from src.quality.panel import load_hourly_panel  # noqa: E402


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _log(msg: str, t0: float) -> None:
    print(f"[{time.time() - t0:7.1f}s] {msg}", flush=True)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (pd.Timestamp,)):
        return str(o)
    raise TypeError(type(o))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=_json_default) + "\n", encoding="utf-8")


def stage_fit(t0: float) -> None:
    C.OUT.mkdir(parents=True, exist_ok=True)
    panel = load_hourly_panel()
    _log("panel loaded", t0)
    vs, table, train_virtual = fit_virtual_station(panel)
    _log(f"virtual station picked: {vs.method}", t0)
    table.to_csv(C.OUT / "virtual_station_comparison.csv", index=False)
    save_virtual_station(vs)
    scored = score_panel(panel, vs)
    _log("panel scored", t0)
    selection, grid = select_thresholds(scored)
    grid.to_csv(C.OUT / "threshold_grid_val.csv", index=False)
    selection["virtual_station"] = {
        "method": vs.method,
        "pick_rule": C.VIRTUAL_PICK_RULE,
        "scale_source": vs.meta.get("scale_source"),
        "scale_by_station_season": {
            f"{vs.station_keys[j]}|{season}": v for (j, season), v in vs.scale.items()
        },
    }
    selection["created_at"] = _now()
    write_json(C.SELECTION_JSON, selection)
    drift_variants_val(scored, vs, train_virtual).to_csv(C.OUT / "drift_variants_val.csv", index=False)
    _log(f"thresholds picked on val: {selection['thresholds']}", t0)


def stage_load(t0: float) -> None:
    """Plan §3.5 (Write step): TRUNCATE + COPY flags, virtual series and the report totals
    into staging. dbt then audits and publishes:
        dbt seed --select tag:v3_quality ; dbt run --select tag:v3_quality ; dbt test --select tag:v3_quality
    """
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    from src.quality.persist import load_quality_to_staging

    summary = load_quality_to_staging()
    summary["loaded_at"] = _now()
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    _log("load stage done", t0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", required=True, choices=["fit", "flag", "inject", "evaluate", "load", "all"])
    args = parser.parse_args(argv)
    t0 = time.time()

    def log(msg: str) -> None:
        _log(msg, t0)

    if args.stage == "fit":
        stage_fit(t0)
        return 0
    if args.stage == "load":
        stage_load(t0)
        return 0
    from src.quality.pipeline import merge_report, run_evaluate, run_flag, run_inject

    if args.stage in ("flag", "all"):
        report = run_flag(log)
        report["created_at"] = _now()
        merge_report("flags", report)
        sel = json.loads(C.SELECTION_JSON.read_text(encoding="utf-8"))
        sel.get("virtual_station", {}).pop("scale_by_station_season", None)
        merge_report("selection_on_val", sel)
        log("flag stage done")
    if args.stage in ("inject", "all"):
        run_inject(log)
    if args.stage in ("evaluate", "all"):
        evaluation = run_evaluate(log)
        evaluation["created_at"] = _now()
        merge_report("evaluation", evaluation)
        log("evaluate stage done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

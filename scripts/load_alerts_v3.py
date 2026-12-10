#!/usr/bin/env python3
"""Load the v3 alert predictions and explanations into staging (TRUNCATE + COPY).

    python scripts/load_alerts_v3.py            # staging.pm25_alert_v3_predictions_raw
                                                # staging.pm25_alert_v3_explanations_raw
    python scripts/load_alerts_v3.py --dry-run  # build the frames, print counts, no database

Inputs: artifacts/classification_v3/flip/predictions_v3_flip.parquet (v1_locked + v3_flip, h = 1),
artifacts/classification_v3/horizons/predictions/h??.parquet (v3_horizons, h = 3 … 24),
artifacts/classification_v3/horizons/explanations_test/h??.parquet. Then build the marts with
dbt run --select tag:v3_alerts and check them with scripts/check_mart_alerts_v3.py.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from src.classification.persist_v3 import (  # noqa: E402
    load_alerts_v3_to_staging,
    load_explanation_frame,
    load_prediction_frame,
    summarize,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="build the frames only, no database")
    args = parser.parse_args()
    if args.dry_run:
        report = {"dry_run": True, **summarize(load_prediction_frame(), load_explanation_frame())}
    else:
        report = load_alerts_v3_to_staging()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

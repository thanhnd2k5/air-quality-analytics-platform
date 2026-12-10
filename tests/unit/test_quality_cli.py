"""CLI contract of scripts/run_quality_monitor.py and the frozen-threshold guard.

No test here opens a database connection: the load stage is checked with the persist
loader replaced and psycopg2.connect blocked.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from src.quality import constants as C
from src.quality.detectors import Thresholds
from src.quality.monitor import frozen_thresholds

ROOT = Path(__file__).resolve().parents[2]


def _cli():
    spec = importlib.util.spec_from_file_location("run_quality_monitor", ROOT / "scripts" / "run_quality_monitor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _forbid_db(monkeypatch) -> None:
    """Any attempt to open a Postgres connection fails the test (unit tests never touch the DB)."""
    import psycopg2

    import src.staging.load as staging_load

    def _no_db(*_args, **_kwargs):
        raise AssertionError("unit tests must not connect to PostgreSQL")

    monkeypatch.setattr(psycopg2, "connect", _no_db)
    monkeypatch.setattr(staging_load, "connect", _no_db)


def test_load_stage_calls_persist_without_db(monkeypatch, capsys):
    import dotenv

    from src.quality import persist

    _forbid_db(monkeypatch)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)  # keep .env out of the test process
    calls: list[object] = []

    def fake_load(conn=None):
        calls.append(conn)
        return {"tables": {persist.FLAGS_TABLE: 0}}

    monkeypatch.setattr(persist, "load_quality_to_staging", fake_load)
    assert _cli().main(["--stage", "load"]) == 0
    assert calls == [None]  # the stage opens its own connection inside persist, once
    assert persist.FLAGS_TABLE in capsys.readouterr().out
    # The loader reads the H1 artifacts the flag stage writes.
    assert persist.FLAGS_PATH == C.OUT / "flags.parquet"
    assert persist.VIRTUAL_PATH == C.OUT / "virtual_series.parquet"
    assert persist.REPORT_PATH == C.OUT / "quality_report.json"


def test_persist_loader_refuses_db_in_unit_tests(monkeypatch):
    """The real loader, with no connection passed, goes through connect(): blocked here."""
    from src.quality import persist

    _forbid_db(monkeypatch)
    monkeypatch.setattr(persist, "load_frames", lambda: {})
    with pytest.raises(AssertionError, match="must not connect"):
        persist.load_quality_to_staging()


def test_unknown_stage_rejected():
    with pytest.raises(SystemExit):
        _cli().main(["--stage", "nope"])


def test_frozen_guard(monkeypatch):
    monkeypatch.setattr(C, "FROZEN_THRESHOLDS", None)
    with pytest.raises(RuntimeError, match="FROZEN_THRESHOLDS is None"):
        frozen_thresholds()


def test_frozen_thresholds_are_complete():
    assert C.FROZEN_THRESHOLDS is not None
    th = Thresholds(**C.FROZEN_THRESHOLDS)
    assert th.k_drop in C.GRID_K_DROP and th.k_up in C.GRID_K_UP
    assert th.stuck_hours in C.GRID_STUCK_L and th.cusum_h in C.GRID_CUSUM_H
    assert abs(sum(C.BUDGET_SHARE.values()) - 1.0) < 1e-9

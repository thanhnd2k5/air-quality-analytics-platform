"""artifacts/advice: the files the API serves agree with the rules and with the score tables.

Skipped when scripts/run_advice.py has not been run.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from src.advice.constants import GROUP_BY_KEY, GROUP_KEYS, HORIZONS, advice_level
from src.advice.core import merge_windows
from src.advice.pipeline import default_day

OUT = Path(__file__).resolve().parents[2] / "artifacts" / "advice"
pytestmark = pytest.mark.skipif(not (OUT / "groups.json").exists(), reason="run scripts/run_advice.py first")


def _station(k: int) -> dict:
    return json.loads((OUT / "safe_hours" / f"station_{k:02d}.json").read_text(encoding="utf-8"))


def test_station_files_small_enough():
    for k in range(1, 13):
        assert (OUT / "safe_hours" / f"station_{k:02d}.json").stat().st_size < 2 * 1024 * 1024


@pytest.mark.parametrize("k", [1, 6, 12])
def test_windows_and_advice_follow_the_calls(k):
    doc = _station(k)
    assert doc["decision_hour"] == 21
    for day in doc["days"]:
        assert day["issued_at"].endswith("T21:00")
        starts = [s["start_hour"] for s in day["slots"]]
        assert starts == list(range(0, 24, 3))
        for key in GROUP_KEYS:
            g = day["groups"][key]
            band = GROUP_BY_KEY[key].unsafe_min_level
            assert [tuple(w) for w in g["windows"]] == merge_windows(starts, [None if u is None else not u for u in g["unsafe"]])
            for s, u, lv in zip(day["slots"], g["unsafe"], g["advice_level"]):
                if u is None:
                    assert lv is None
                    continue
                assert lv == advice_level(s["pred_level"], u, band)
                assert (lv >= band) == u


def test_slot_probabilities_add_up_to_group_score():
    doc = _station(4)
    for day in doc["days"][:40]:
        for i, s in enumerate(day["slots"]):
            if not s["available"]:
                continue
            p = s["p_levels"]
            assert day["groups"]["healthy"]["p_unsafe"][i] == pytest.approx(p[3], abs=2e-4)
            assert day["groups"]["children"]["p_unsafe"][i] == pytest.approx(p[2] + p[3], abs=2e-4)


def test_export_matches_score_tables():
    doc = json.loads((OUT / "groups.json").read_text(encoding="utf-8"))
    test = pd.read_csv(OUT / "test_metrics.csv", dtype={"horizon_h": str})
    win = pd.read_csv(OUT / "safe_window_metrics.csv")
    cuts = json.loads((OUT / "val_cutoffs.json").read_text(encoding="utf-8"))["cuts"]
    for g in doc["groups"]:
        for row in g["test"]:
            sel = test[(test["group"] == g["key"]) & (test["horizon_h"] == row["horizon_h"]) & (test["scope"] == "all_rows")
                       & (test["method"] == "model") & (test["metric"] == "recall")]
            assert row["recall"]["point"] == pytest.approx(float(sel["point"].iloc[0]))
            if row["horizon_h"] != "all":
                assert row["cut"] == cuts[g["key"]]["model"][row["horizon_h"]]
        sel = win[(win["group"] == g["key"]) & (win["truth"] == doc["primary_truth"]) & (win["scope"] == "common_rows")
                  & (win["method"] == "model") & (win["metric"] == "safe_reliability")]
        assert g["windows"][doc["primary_truth"]]["methods"]["model"]["safe_reliability"]["point"] == pytest.approx(
            float(sel["point"].iloc[0])
        )
    assert len(doc["groups"]) == 4 and doc["sources"]


def test_children_and_elderly_share_cutoffs():
    cuts = json.loads((OUT / "val_cutoffs.json").read_text(encoding="utf-8"))["cuts"]
    assert cuts["children"] == cuts["elderly"]
    assert set(cuts["healthy"]["model"]) == {str(h) for h in HORIZONS}


def test_default_day_reads_outcomes_only():
    s = pd.read_parquet(OUT / "slots_test.parquet")
    one = s[s["station_key"] == 4]
    d1 = default_day(one)
    shuffled = one.copy()
    for g in GROUP_KEYS:
        shuffled[f"{g}__model"] = 1 - shuffled[f"{g}__model"].clip(lower=0)
        shuffled[f"{g}__p"] = 0.5
    assert default_day(shuffled) == d1
    assert d1 == _station(4)["default_date"]

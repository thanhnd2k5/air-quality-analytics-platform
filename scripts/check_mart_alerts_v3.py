#!/usr/bin/env python3
"""Compare mart.mart_pm25_alerts_v3 / mart_pm25_alert_v3_explanations to the v3 artifacts.

Rebuilt in the warehouse with GROUP BY, the numbers must equal the modelling run's:

- H2 (h = 1, test): confusion counts, F1, onsets caught and switch-hour accuracy (up / down /
  all / stay) of v3_flip and v1_locked against artifacts/classification_v3/flip/metrics.csv and
  flip_accuracy.csv, plus the published figures (F1 0.927769 / 0.926969, onsets 392 / 304);
  persistence against its metrics.csv row.
- H3 (h = 3, 6, …, 24; val and test): the raw model's 4×4 confusion matrix (pred_level_raw)
  against confusion_4x4.csv, and macro-F1, quadratic kappa, Đỏ F1, Brier Đỏ (p_alert = raw
  p(Đỏ)), alert F1 of the chosen causal model and of the persistence baseline against
  artifacts/classification_v3/horizons/metrics.csv; the strip the web shows (pred_level,
  raw or smoothed) against strip_smoothing.csv.
- Row counts against the parquets; explanations row / hour counts.

Writes artifacts/classification_v3/mart_alert_v3_checks.json; exits 1 on any mismatch.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from src.classification.multi_horizon import (  # noqa: E402
    macro_f1_from_cm,
    per_class_f1,
    quadratic_kappa_from_cm,
)
from src.classification.persist_v3 import (  # noqa: E402
    EXPLAIN_DIR,
    FLIP_DIR,
    FLIP_PRED_PATH,
    HORIZON_DIR,
    HORIZON_LOCK_PATH,
    HORIZON_PRED_DIR,
    MODEL_FLIP,
    MODEL_HORIZONS,
    MODEL_V1,
    N_LEVELS,
)
from src.eda.db import fetch_dicts  # noqa: E402

MART = "mart.mart_pm25_alerts_v3"
EXPLAIN_MART = "mart.mart_pm25_alert_v3_explanations"
OUT = ROOT / "artifacts" / "classification_v3" / "mart_alert_v3_checks.json"
TOL = 1e-6

# metrics.csv / flip_accuracy.csv model names of the two 1 h models.
FLIP_ARTIFACT_MODEL = {MODEL_FLIP: "flip_histgb", MODEL_V1: "old_locked_histgb"}
# The figures quoted in the decision notes and the plan (test, h = 1).
PUBLISHED_1H = {
    MODEL_FLIP: {"f1": 0.927769, "onsets_detected": 392},
    MODEL_V1: {"f1": 0.926969, "onsets_detected": 304},
}
SWITCH_HOURS = {"switch_up": "up", "switch_down": "down"}


def _f1(tp: int, fp: int, fn: int) -> float:
    d = 2 * tp + fp + fn
    return 2 * tp / d if d else 0.0


def _binary(model_version: str, horizon: int, split: str, outcome_col: str = "outcome") -> dict[str, int]:
    rows = fetch_dicts(
        f"""
        select {outcome_col} as outcome, count(*)::bigint as n
        from {MART}
        where model_version = %s and horizon_h = %s and split = %s
        group by 1
        """,
        (model_version, horizon, split),
    )
    got = {r["outcome"].lower(): int(r["n"]) for r in rows}
    return {k: got.get(k, 0) for k in ("tp", "fp", "fn", "tn")}


def _close(a: float, b: float) -> bool:
    return bool(np.isfinite(a) and np.isfinite(b) and abs(a - b) <= TOL)


def check_one_hour(issues: list[str]) -> dict[str, Any]:
    metrics = pd.read_csv(FLIP_DIR / "metrics.csv")
    acc = pd.read_csv(FLIP_DIR / "flip_accuracy.csv")
    out: dict[str, Any] = {}
    for version, art_name in FLIP_ARTIFACT_MODEL.items():
        exp = metrics[(metrics["model"] == art_name) & (metrics["split"] == "test")].iloc[0]
        got = _binary(version, 1, "test")
        for k in ("tp", "fp", "fn", "tn"):
            if got[k] != int(exp[k]):
                issues.append(f"{version} h1 test {k}: mart={got[k]} artifact={int(exp[k])}")
        f1 = _f1(got["tp"], got["fp"], got["fn"])
        if not _close(f1, float(exp["f1"])):
            issues.append(f"{version} h1 test F1: mart={f1:.6f} artifact={float(exp['f1']):.6f}")
        if round(f1, 6) != PUBLISHED_1H[version]["f1"]:
            issues.append(f"{version} h1 test F1 {f1:.6f} != published {PUBLISHED_1H[version]['f1']}")

        sw = fetch_dicts(
            f"""
            select switch_direction as d,
                   count(*)::bigint as n,
                   count(*) filter (where pred_alert = y_alert)::bigint as correct
            from {MART}
            where model_version = %s and horizon_h = 1 and split = 'test'
            group by 1
            """,
            (version,),
        )
        by_dir = {r["d"]: (int(r["n"]), int(r["correct"])) for r in sw}
        onsets, detected = by_dir.get("up", (0, 0))
        if onsets != int(exp["onsets"]) or detected != int(exp["onsets_detected"]):
            issues.append(
                f"{version} onsets: mart={detected}/{onsets} artifact={int(exp['onsets_detected'])}/{int(exp['onsets'])}"
            )
        if detected != PUBLISHED_1H[version]["onsets_detected"]:
            issues.append(f"{version} onsets caught {detected} != published {PUBLISHED_1H[version]['onsets_detected']}")
        switch_n = sum(by_dir.get(d, (0, 0))[0] for d in ("up", "down"))
        switch_ok = sum(by_dir.get(d, (0, 0))[1] for d in ("up", "down"))
        mart_hours = {
            "switch_up": by_dir.get("up", (0, 0)),
            "switch_down": by_dir.get("down", (0, 0)),
            "switch_all": (switch_n, switch_ok),
            "stay": by_dir.get("stay", (0, 0)),
        }
        art = acc[(acc["model"] == art_name) & (acc["split"] == "test")].set_index("hours")
        for hours, (n, correct) in mart_hours.items():
            if n != int(art.loc[hours, "n"]) or correct != int(art.loc[hours, "correct"]):
                issues.append(
                    f"{version} {hours}: mart={correct}/{n} artifact={int(art.loc[hours, 'correct'])}/{int(art.loc[hours, 'n'])}"
                )
        out[version] = {
            "test_confusion": got,
            "test_f1": round(f1, 6),
            "onsets": onsets,
            "onsets_detected": detected,
            "switch_hours": {k: {"n": n, "correct": c, "accuracy": c / n if n else None} for k, (n, c) in mart_hours.items()},
        }

    exp_p = metrics[(metrics["model"] == "persistence") & (metrics["split"] == "test")].iloc[0]
    for version in FLIP_ARTIFACT_MODEL:
        got = _binary(version, 1, "test", "persistence_outcome")
        for k in ("tp", "fp", "fn", "tn"):
            if got[k] != int(exp_p[k]):
                issues.append(f"persistence h1 ({version} rows) {k}: mart={got[k]} artifact={int(exp_p[k])}")
    out["persistence"] = {"test_confusion": got, "test_f1": round(_f1(got["tp"], got["fp"], got["fn"]), 6)}
    return out


def _cm(horizon: int, split: str, pred_col: str) -> np.ndarray:
    rows = fetch_dicts(
        f"""
        select y_level, {pred_col} as p, count(*)::bigint as n
        from {MART}
        where model_version = %s and horizon_h = %s and split = %s
        group by 1, 2
        """,
        (MODEL_HORIZONS, horizon, split),
    )
    cm = np.zeros((N_LEVELS, N_LEVELS), dtype=np.int64)
    for r in rows:
        cm[int(r["y_level"]), int(r["p"])] = int(r["n"])
    return cm


def _level_scores(cm: np.ndarray, binary: dict[str, int], brier: float | None) -> dict[str, float]:
    return {
        "macro_f1": macro_f1_from_cm(cm),
        "kappa_qw": quadratic_kappa_from_cm(cm),
        "f1_red": float(per_class_f1(cm)[N_LEVELS - 1]),
        "alert_f1": _f1(binary["tp"], binary["fp"], binary["fn"]),
        **({"brier_red": brier} if brier is not None else {}),
    }


def check_horizons(issues: list[str]) -> dict[str, Any]:
    metrics = pd.read_csv(HORIZON_DIR / "metrics.csv")
    conf = pd.read_csv(HORIZON_DIR / "confusion_4x4.csv")
    strip = pd.read_csv(HORIZON_DIR / "strip_smoothing.csv")
    display = json.loads(HORIZON_LOCK_PATH.read_text(encoding="utf-8")).get("strip", {}).get("display_variant", "raw")
    causal = metrics[metrics["mode"] == "causal"]
    out: dict[str, Any] = {"display_variant": display}
    for horizon in sorted(causal["horizon_h"].unique()):
        for split in ("val", "test"):
            sub = causal[(causal["horizon_h"] == horizon) & (causal["split"] == split)]
            chosen = sub[sub["chosen"].astype(str) == "True"].iloc[0]
            pers = sub[sub["model"] == "persistence"].iloc[0]

            cm = _cm(int(horizon), split, "pred_level_raw")
            c = conf[
                (conf["horizon_h"] == horizon)
                & (conf["mode"] == "causal")
                & (conf["split"] == split)
                & (conf["model"] == chosen["model"])
            ]
            cm_art = np.zeros((N_LEVELS, N_LEVELS), dtype=np.int64)
            for r in c.itertuples():
                cm_art[int(r.true_level), int(r.pred_level)] = int(r.count)
            if not np.array_equal(cm, cm_art):
                issues.append(f"h{horizon} {split} 4x4 confusion differs from confusion_4x4.csv")
            if int(cm.sum()) != int(chosen["n"]):
                issues.append(f"h{horizon} {split} rows: mart={int(cm.sum())} artifact={int(chosen['n'])}")

            brier = fetch_dicts(
                f"""
                select avg(power(p_alert - (y_level = 3)::int, 2)) as brier
                from {MART}
                where model_version = %s and horizon_h = %s and split = %s
                """,
                (MODEL_HORIZONS, int(horizon), split),
            )[0]["brier"]
            model_scores = _level_scores(cm, _binary(MODEL_HORIZONS, int(horizon), split), float(brier))
            pers_scores = _level_scores(
                _cm(int(horizon), split, "persistence_level"),
                _binary(MODEL_HORIZONS, int(horizon), split, "persistence_outcome"),
                None,
            )
            for name, scores, exp in (("model", model_scores, chosen), ("persistence", pers_scores, pers)):
                for k, v in scores.items():
                    # Brier is a float sum over ~45k rows (float32 inputs); allow rounding noise.
                    tol = 1e-5 if k == "brier_red" else TOL
                    if not abs(v - float(exp[k])) <= tol:
                        issues.append(f"h{horizon} {split} {name} {k}: mart={v:.6f} artifact={float(exp[k]):.6f}")
            shown = strip[(strip["horizon_h"] == horizon) & (strip["split"] == split) & (strip["variant"] == display)]
            cm_shown = _cm(int(horizon), split, "pred_level")
            if not shown.empty:
                for k, v in (("macro_f1", macro_f1_from_cm(cm_shown)), ("kappa_qw", quadratic_kappa_from_cm(cm_shown))):
                    if not abs(v - float(shown.iloc[0][k])) <= TOL:
                        issues.append(f"h{horizon} {split} shown strip ({display}) {k}: mart={v:.6f} artifact={float(shown.iloc[0][k]):.6f}")
            out[f"h{horizon}_{split}"] = {
                "chosen_model": chosen["model"],
                "shown_macro_f1": round(macro_f1_from_cm(cm_shown), 6),
                "n": int(cm.sum()),
                "confusion_4x4": cm.tolist(),
                "model": {k: round(v, 6) for k, v in model_scores.items()},
                "persistence": {k: round(v, 6) for k, v in pers_scores.items()},
            }
    return out


def check_counts(issues: list[str]) -> dict[str, Any]:
    flip_rows = len(pd.read_parquet(FLIP_PRED_PATH, columns=["station_key"]))
    hz = pd.concat([pd.read_parquet(f, columns=["horizon_h"]) for f in sorted(HORIZON_PRED_DIR.glob("h*.parquet"))])
    expl = pd.concat(
        [
            pd.read_parquet(f, columns=["station_key", "event_time_local", "horizon_h"])
            for f in sorted(EXPLAIN_DIR.glob("h*.parquet"))
        ]
    )
    expected = {
        (MODEL_V1, 1): flip_rows,
        (MODEL_FLIP, 1): flip_rows,
        **{(MODEL_HORIZONS, int(h)): int(n) for h, n in hz["horizon_h"].value_counts().items()},
    }
    rows = fetch_dicts(
        f"select model_version, horizon_h, count(*)::bigint as n from {MART} group by 1, 2"
    )
    got = {(r["model_version"], int(r["horizon_h"])): int(r["n"]) for r in rows}
    for key, n in expected.items():
        if got.get(key) != n:
            issues.append(f"rows {key}: mart={got.get(key)} parquet={n}")
    for key in set(got) - set(expected):
        issues.append(f"unexpected rows {key}: {got[key]}")
    e = fetch_dicts(
        f"""
        select count(*)::bigint as n,
               count(distinct (station_key, event_time_local, horizon_h))::bigint as hours
        from {EXPLAIN_MART}
        """
    )[0]
    exp_hours = int(len(expl.drop_duplicates()))
    if int(e["n"]) != len(expl) or int(e["hours"]) != exp_hours:
        issues.append(f"explanations: mart={e['n']} rows / {e['hours']} hours, parquet={len(expl)} / {exp_hours}")
    return {
        "rows": {f"{k[0]}_h{k[1]}": v for k, v in sorted(got.items())},
        "explanation_rows": int(e["n"]),
        "explained_hours": int(e["hours"]),
    }


def main() -> int:
    issues: list[str] = []
    report = {
        "counts": check_counts(issues),
        "h1": check_one_hour(issues),
        "horizons": check_horizons(issues),
    }
    report = {"ok": not issues, **report, "issues": issues}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(OUT), "ok": report["ok"], "issues": issues}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

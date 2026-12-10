"""Pure helpers for the v3 whole-day strip (H3: +3 … +24 h, every 3 h).

No database or FastAPI imports, so tests/unit can load this module on its own.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

FLIP_HORIZON = 1  # the H2 state-switch / old locked model
STRIP_HORIZONS = (3, 6, 9, 12, 15, 18, 21, 24)
V3_HORIZONS = (FLIP_HORIZON, *STRIP_HORIZONS)
N_LEVELS = 4
STRIP_VARIANTS = ("raw", "smoothed")

DEFAULT_ORIGIN_RULE_VI = (
    "Giờ gốc mặc định: trong các giờ gốc của tập kiểm tra có đủ 8 ô và mức thực tế đổi ít nhất "
    "một lần trong 24 giờ sau, lấy giờ đứng giữa theo thời gian (trung vị). Luật này không nhìn "
    "vào dự báo của mô hình."
)


def horizons_text() -> str:
    return ", ".join(str(h) for h in V3_HORIZONS)


def display_variant(lock: Mapping[str, Any] | None) -> str:
    """Strip variant chosen on validation (model_lock.json ``strip.display_variant``); raw if unknown."""
    v = str(((lock or {}).get("strip") or {}).get("display_variant", "raw"))
    return v if v in STRIP_VARIANTS else "raw"


def bootstrap_mode(variant: str, metric: str) -> str:
    """bootstrap_test.csv ``mode`` holding the CI for the strip the web shows.

    The smoothed strip only changes the four-level decision; the binary alert (alert_f1)
    stays the raw model's, so its CI is always the ``causal`` row.
    """
    return "causal_smoothed" if variant == "smoothed" and metric != "alert_f1" else "causal"


def default_origin(qualifying: Iterable[datetime]) -> datetime | None:
    """DEFAULT_ORIGIN_RULE_VI over origins that already passed the SQL filter
    (8 cells, ≥ 2 distinct actual levels): the lower median by time."""
    times = sorted(qualifying)
    if not times:
        return None
    return times[(len(times) - 1) // 2]


def strip_cells(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One dict per STRIP_HORIZONS, in order; a horizon without a row keeps None values."""
    by_h = {int(r["horizon_h"]): r for r in rows}
    out = []
    for h in STRIP_HORIZONS:
        r = by_h.get(h)
        if r is None:
            out.append({"horizon_h": h, "available": False})
            continue
        p = [r.get(f"p_level_{k}") for k in range(N_LEVELS)]
        out.append(
            {
                "horizon_h": h,
                "available": True,
                "target_time": r["target_time_local"],
                "pred_level": None if r.get("pred_level") is None else int(r["pred_level"]),
                "pred_level_raw": None if r.get("pred_level_raw") is None else int(r["pred_level_raw"]),
                "p_level": None if any(v is None for v in p) else [float(v) for v in p],
                "y_level": None if r.get("y_level") is None else int(r["y_level"]),
                "pm25_target": None if r.get("y_pm25_target") is None else float(r["y_pm25_target"]),
                "has_explanation": bool(r.get("has_explanation")),
            }
        )
    return out


def per_horizon_counts(rows: Iterable[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    """Grouped counts (horizon_h, y_level, pred_level, persistence_level, n) → per horizon:
    4×4 confusion of the model and of persistence, and accuracy on "giờ đổi mức"
    (actual level at t+h ≠ level at t) and on the other hours."""
    out: dict[int, dict[str, Any]] = {}
    for r in rows:
        if r["y_level"] is None or r["pred_level"] is None or r["persistence_level"] is None:
            continue
        h = int(r["horizon_h"])
        d = out.setdefault(
            h,
            {
                "cm_model": [[0] * N_LEVELS for _ in range(N_LEVELS)],
                "cm_persistence": [[0] * N_LEVELS for _ in range(N_LEVELS)],
                "n": 0,
                "n_change": 0,
                "ok_change_model": 0,
                "ok_change_persistence": 0,
                "ok_stay_model": 0,
                "ok_stay_persistence": 0,
            },
        )
        y, p, c, n = int(r["y_level"]), int(r["pred_level"]), int(r["persistence_level"]), int(r["n"])
        d["cm_model"][y][p] += n
        d["cm_persistence"][y][c] += n
        d["n"] += n
        kind = "change" if y != c else "stay"
        if kind == "change":
            d["n_change"] += n
        if p == y:
            d[f"ok_{kind}_model"] += n
        if c == y:
            d[f"ok_{kind}_persistence"] += n
    for d in out.values():
        n_stay = d["n"] - d["n_change"]
        d["share_change"] = d["n_change"] / d["n"] if d["n"] else None
        for who in ("model", "persistence"):
            d[f"acc_change_{who}"] = d[f"ok_change_{who}"] / d["n_change"] if d["n_change"] else None
            d[f"acc_stay_{who}"] = d[f"ok_stay_{who}"] / n_stay if n_stay else None
    return out


# ---------------------------------------------------------------------------
# Horizon curve (binary ≥ 115): one line per input mode (plan §6)
# ---------------------------------------------------------------------------
CURVE_MODE_BASE = "causal"
CURVE_MODE_SENTINEL = "causal_sentinel"
CURVE_MODE_ASSUMED = "perfect_prog"
CURVE_MODES = (CURVE_MODE_BASE, CURVE_MODE_SENTINEL, CURVE_MODE_ASSUMED)
CURVE_LINE_LABEL_VI = {
    CURVE_MODE_BASE: "(A) không trạm gác",
    CURVE_MODE_SENTINEL: "(A) có trạm gác",
    CURVE_MODE_ASSUMED: "Giả định: biết trước thời tiết thật lúc t+h",
}


def product_curve_mode(lock: Mapping[str, Any] | None, modes_present: Iterable[str]) -> str:
    """Curve line of the feature set the strip uses (model_lock.json ``feature_set``)."""
    present = set(modes_present)
    if str((lock or {}).get("feature_set", "base")) == "sentinel" and CURVE_MODE_SENTINEL in present:
        return CURVE_MODE_SENTINEL
    return CURVE_MODE_BASE


def gap_end(points: Iterable[Mapping[str, Any]], mode: str) -> int | None:
    """GAP_END_RULE on one line: the first horizon whose 95% lower bound is not above 0."""
    line = sorted((p for p in points if p["mode"] == mode), key=lambda p: int(p["horizon_h"]))
    for p in line:
        if not p["gap_positive"]:
            return int(p["horizon_h"])
    return None

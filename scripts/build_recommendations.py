#!/usr/bin/env python3
"""Khuyến nghị "nên làm gì" for the main analysis pages, built from the artifacts.

Every number in a recommendation is read here from an artifact file; nothing is typed
by hand. Each item says who it is for (audience), what to do (action), why (reason,
with the number), where the number comes from (source) and how strong the evidence is
(strength: "chắc chắn" when the 95% interval excludes 0 or the result is a plain count,
"gợi ý" when the interval includes 0, the gain is an upper bound or it is a single case).

Where the wording depends on the direction of a result (e.g. "chưa đủ bằng chứng"), the
builder checks that direction and stops if the artifact says otherwise, so a rerun with
different results cannot silently publish a sentence the numbers no longer support.

    python scripts/build_recommendations.py          # writes artifacts/recommendations/recommendations.json

The dashboard API serves the file at GET /api/recommendations?page=<key>.
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts"
OUT = ART / "recommendations" / "recommendations.json"

SURE = "chắc chắn"
HINT = "gợi ý"
STRENGTHS = (SURE, HINT)

POLICY_LOCK = "policy_eval/policy_eval_lock.json"
POLICY_HEATING = "policy_eval/heating_audit.csv"
GUARD_REPORT = "quality/guardian/guardian_report.json"
GUARD_COUNTS = "quality/guardian/severity_counts.csv"
GUARD_SEVERITY = "quality/guardian/severity.parquet"
IF_FALSE_ALARMS = "quality/guardian/isolation/false_alarms.csv"
IF_RECALL = "quality/guardian/isolation/recall_by_fault_type.csv"
WITNESS = "quality/witness/witness_summary.json"
DOWNSTREAM = "quality/downstream_alert_impact.csv"
BLIND_CASES = "quality/blind_review/cases.csv"
BLIND_SCORES = "quality/blind_review_key/scores.json"
FLIP_BOOT = "classification_v3/flip/bootstrap_ci.json"
FLIP_SENTINEL = "classification_v3/flip/sentinel_ablation/val_decision.json"
H3_BASE_BOOT = "classification_v3/horizons_base/bootstrap_test.csv"
H3_METRICS = "classification_v3/horizons/metrics.csv"
H3_LAG = "classification_v3/horizons/sentinel_ablation/val_lag_sensitivity_h24.json"

PAGE_TITLES = {
    "chinh-sach": "Đánh giá chính sách",
    "nguoi-gac": "Người gác dữ liệu",
    "may-do-hong": "Máy đo hỏng",
    "doi-trang-thai": "Cảnh báo đổi trạng thái",
    "bao-truoc": "Báo trước cả ngày",
}


class WordingGuard(RuntimeError):
    """An artifact no longer supports the sentence written for it."""


def guard(cond: bool, msg: str) -> None:
    if not cond:
        raise WordingGuard(msg)


# ── reading ──────────────────────────────────────────────────────────────────


def _path(rel: str) -> Path:
    p = ART / rel
    if not p.is_file():
        raise FileNotFoundError(f"Thiếu artifacts/{rel}")
    return p


def read_json(rel: str) -> dict:
    return json.loads(_path(rel).read_text(encoding="utf-8"))


def read_csv(rel: str) -> list[dict[str, str]]:
    with _path(rel).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def pick(rows: list[dict[str, str]], **where: str) -> dict[str, str]:
    hits = [r for r in rows if all(r.get(k) == v for k, v in where.items())]
    if len(hits) != 1:
        raise LookupError(f"{where}: {len(hits)} rows")
    return hits[0]


def f(x: str | float | int) -> float:
    return float(x)


# ── Vietnamese number formatting ─────────────────────────────────────────────

MINUS = "−"


def vn(x: float, d: int = 1, sign: bool = False) -> str:
    """12345.678 → "12.345,7"; sign=True adds "+" / "−"."""
    neg = x < 0 and round(abs(x), d) != 0
    body = f"{abs(x):,.{d}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    if sign:
        return ("+" if not neg else MINUS) + body
    return (MINUS if neg else "") + body


def pct(x: float, d: int = 1, sign: bool = False) -> str:
    """A share 0..1 → "12,3%"."""
    return f"{vn(100 * x, d, sign)}%"


def ci(lo: float, hi: float, d: int = 1, scale: float = 1.0, unit: str = "", sign: bool = True) -> str:
    u = f" {unit}" if unit else ""
    return f"KTC 95%: {vn(lo * scale, d, sign)} … {vn(hi * scale, d, sign)}{u}"


def excludes_zero(lo: float, hi: float) -> bool:
    return lo > 0 or hi < 0


def item(audience: str, action: str, reason: str, source: str, strength: str) -> dict[str, str]:
    assert strength in STRENGTHS, strength
    _path(source)
    return {
        "audience": audience,
        "action": action,
        "reason": reason,
        "source": f"artifacts/{source}",
        "strength": strength,
    }


# ── pages ────────────────────────────────────────────────────────────────────


def policy() -> list[dict]:
    lock = read_json(POLICY_LOCK)
    sc = lock["scorecard_2013_2017"]
    y0, y1 = lock["span_start"][:4], lock["span_end"][:4]
    items = []

    pm = sc["PM2.5"]
    lo, hi = pm["theil_sen_ci95"]
    guard(pm["norm_pct_change_2013_2017"] < 0 and hi < 0, "PM2.5 không còn giảm rõ")
    items.append(item(
        "Chính quyền thành phố",
        "Giữ các biện pháp giảm phát thải của Kế hoạch khí sạch",
        f"PM2.5 đã trừ thời tiết giảm {vn(-pm['norm_pct_change_2013_2017'])}% từ {y0} đến {y1}, "
        f"{vn(pm['theil_sen_slope_per_year'], 1, True)} µg/m³ mỗi năm ({ci(lo, hi)}).",
        POLICY_LOCK,
        SURE,
    ))

    rising = [p for p, v in sc.items() if v["norm_pct_change_2013_2017"] > 0]
    guard(rising == ["O3"], f"chất tăng: {rising}")
    o3 = sc["O3"]
    lo, hi = o3["theil_sen_ci95"]
    items.append(item(
        "Chính quyền thành phố",
        "Đặt chỉ tiêu và biện pháp riêng cho O₃",
        f"O₃ là chất duy nhất tăng sau khi trừ thời tiết: {vn(o3['norm_pct_change_2013_2017'], 1, True)}%, "
        f"{vn(o3['theil_sen_slope_per_year'], 2, True)} µg/m³ mỗi năm ({ci(lo, hi, 2)}).",
        POLICY_LOCK,
        SURE if excludes_zero(lo, hi) else HINT,
    ))

    pm10, no2, so2 = sc["PM10"], sc["NO2"], sc["SO2"]
    slow = max(pm10["norm_pct_change_2013_2017"], no2["norm_pct_change_2013_2017"])
    guard(slow < 0 and slow > pm["norm_pct_change_2013_2017"] > so2["norm_pct_change_2013_2017"],
          "thứ tự giảm PM10/NO2 < PM2.5 < SO2 đã đổi")
    items.append(item(
        "Chính quyền thành phố",
        "Xem lại biện pháp cho bụi thô PM10 và NO₂, hai chất giảm chậm",
        f"Đã trừ thời tiết, PM10 chỉ giảm {vn(-pm10['norm_pct_change_2013_2017'])}% và NO₂ "
        f"{vn(-no2['norm_pct_change_2013_2017'])}%, so với PM2.5 {vn(-pm['norm_pct_change_2013_2017'])}% "
        f"và SO₂ {vn(-so2['norm_pct_change_2013_2017'])}%.",
        POLICY_LOCK,
        HINT,  # no interval on the difference between pollutants
    ))

    heat = [r for r in read_csv(POLICY_HEATING) if r["pollutant"] == "PM2.5"]
    worst = max(heat, key=lambda r: f(r["met_anomaly"]))
    first = heat[0]
    guard(f(worst["met_ci95_low"]) > 0, "mùa thời tiết xấu nhất không còn rõ")
    items.append(item(
        "Trường học / người dân",
        "Vẫn theo dõi cảnh báo ô nhiễm mỗi mùa đông, kể cả khi xu hướng năm đang giảm",
        f"Mùa sưởi {worst['heating_season']}, thời tiết xấu cộng thêm {vn(f(worst['met_anomaly']))} µg/m³ PM2.5 "
        f"({ci(f(worst['met_ci95_low']), f(worst['met_ci95_high']))}); số đo cả mùa lên "
        f"{vn(f(worst['observed']))} µg/m³.",
        POLICY_HEATING,
        SURE,
    ))

    guard(
        f(worst["observed"]) > f(first["observed"])
        and f(worst["norm_ci95_high"]) < f(first["norm_ci95_low"]),
        "số thô và số đã trừ thời tiết không còn ngược chiều",
    )
    items.append(item(
        "Nhóm phân tích dữ liệu",
        "Chấm chính sách bằng số đã trừ thời tiết, không bằng số đo thô",
        f"Mùa {worst['heating_season']} số đo thô ({vn(f(worst['observed']))}) cao hơn mùa {first['heating_season']} "
        f"({vn(f(first['observed']))}), nhưng số đã trừ thời tiết giảm từ {vn(f(first['norm_seasonal']))} "
        f"xuống {vn(f(worst['norm_seasonal']))} µg/m³.",
        POLICY_HEATING,
        SURE,
    ))
    return items


def guardian() -> list[dict]:
    rep = read_json(GUARD_REPORT)
    sev, notify, sim = rep["severity"], rep["notify"], rep["simulate"]
    items = []

    fa = read_csv(IF_FALSE_ALARMS)
    old = pick(fa, detector="old_guardian", split="test")
    both = pick(fa, detector="both", split="test")
    lo, hi = f(both["delta_ci_lo"]), f(both["delta_ci_hi"])
    guard(lo > 0, "Isolation Forest không còn làm tăng báo nhầm rõ")
    items.append(item(
        "Nhóm phân tích dữ liệu",
        "Đừng bật bộ dò đa chất (Isolation Forest); giữ người gác hiện tại",
        f"Gộp thêm nó, báo nhầm tăng từ {vn(f(old['alarm_episodes_per_station_month']), 2)} lên "
        f"{vn(f(both['alarm_episodes_per_station_month']), 2)} đợt mỗi trạm mỗi tháng ({ci(lo, hi, 2)}), "
        "mà gần như không bắt thêm lỗi.",
        IF_FALSE_ALARMS,
        SURE,
    ))

    counts = read_csv(GUARD_COUNTS)
    total = int(pick(counts, scope="all", severity="Nghiêm trọng")["hours"])
    by_station = [r for r in counts if r["scope"] == "station" and r["severity"] == "Nghiêm trọng"]
    top = max(by_station, key=lambda r: int(r["hours"]))
    name = top["station_name"]
    last_year = max(r["year"] for r in counts if r["scope"] == "station_year")
    in_last = pick(counts, scope="station_year", year=last_year, station_name=name, severity="Nghiêm trọng")
    guard(int(top["hours"]) * 2 > total, f"{name} không còn chiếm quá nửa giờ Nghiêm trọng")
    import pandas as pd  # only for the wording guard below

    sev_rows = pd.read_parquet(_path(GUARD_SEVERITY), columns=["station_name", "severity", "detectors"])
    at = sev_rows[(sev_rows.station_name == name) & (sev_rows.severity == "Nghiêm trọng")]
    guard((at.detectors == "DRIFT").sum() * 2 > len(at), f"giờ Nghiêm trọng ở {name} không còn chủ yếu là DRIFT")
    items.append(item(
        "Trung tâm quan trắc",
        f"Kiểm tra máy đo {name}, đối chiếu với trạm lân cận trước khi kết luận là hỏng",
        f"{top['hours']} trong {total} giờ Nghiêm trọng (2013–{last_year}) là ở {name}, "
        f"{in_last['hours']} giờ trong năm {last_year}; phần lớn là cờ lệch dần.",
        GUARD_COUNTS,
        HINT,  # the level measures how much the alert depends on the hour, not that the sensor is broken
    ))

    case = sev["case_20161220_15h"]
    guard(case["severity"] == "Đáng chú ý", "ca 20/12/2016 không còn ở mức Đáng chú ý")
    items.append(item(
        "Trung tâm quan trắc",
        "Gửi thông báo từ mức Đáng chú ý trở lên, không chỉ mức Nghiêm trọng",
        f"Ca Wanshouxigong 20/12/2016 (cảnh báo {pct(case['p_raw'])} → {pct(case['p_sub'])}) chỉ ở mức "
        f"Đáng chú ý; mức này chỉ thêm {notify['by_level']['Đáng chú ý']} tin trong 2013–2016, "
        f"cạnh {notify['by_level']['Nghiêm trọng']} tin Nghiêm trọng.",
        GUARD_REPORT,
        HINT,  # one real case
    ))

    missed = [x for x in sim["faults"] if not x["detected"]]
    caught = [x for x in sim["faults"] if x["detected"]]
    guard(len(missed) == 1 and missed[0]["fault_type"] == "SPIKE", "mô phỏng không còn chỉ bỏ sót lỗi nhảy")
    spike = missed[0]
    drop = next(x for x in caught if x["fault_type"] == "DROP")
    items.append(item(
        "Trung tâm quan trắc",
        "Tự rà các số đo nhảy vọt lên cao; người gác không bắt được loại lỗi này",
        f"Trong mô phỏng, lỗi nhảy ×{spike['param']:g} bị bỏ sót (z {vn(spike['max_abs_z_in_fault'])} "
        f"< ngưỡng {sim['thresholds']['k_up']:g}); đứng số và tụt về {drop['param']:g} đều bị bắt.",
        GUARD_REPORT,
        HINT,  # one seeded simulation; the measured recall is on Máy đo hỏng
    ))

    items.append(item(
        "Nhóm phân tích dữ liệu",
        "Bổ sung đầu vào còn thiếu để chấm mức cho mọi giờ có cờ",
        f"{vn(sev['without_model_row'], 0)} trong {vn(sev['alarm_station_hours'], 0)} giờ có cờ không chấm "
        "được mức vì thiếu đầu vào, nên mặc định là Theo dõi.",
        GUARD_REPORT,
        SURE,
    ))
    return items


def sensor_fault() -> list[dict]:
    w = read_json(WITNESS)
    reasons = w["by_mode_reason"]
    stations = ", ".join(reasons["causal|SPIKE_DROP"].get("by_station", {}) or w["alignment_best_lag"])
    y0, y1 = w["period"]["start"][:4], w["period"]["end"][:4]
    items = []

    drop = reasons["causal|SPIKE_DROP"]
    guard(drop["n_virtual"] == drop["n_decided"], "đối chứng không còn xác nhận mọi giờ tụt")
    items.append(item(
        "Trung tâm quan trắc",
        "Coi số đo tụt đột ngột giữa đợt ô nhiễm là lỗi máy; dùng số trạm ảo thay",
        f"Máy đối chứng của Đại sứ quán Mỹ xác nhận {drop['n_virtual']}/{drop['n_decided']} giờ bị cờ "
        f"“tụt bất thường” là số sai ({stations}, {y0}–{y1}).",
        WITNESS,
        SURE,
    ))

    rows = read_csv(DOWNSTREAM)
    a = pick(rows, model="old_locked", input="corrupted", subset="affected_rows")
    b = pick(rows, model="old_locked", input="substituted", subset="affected_rows")
    c = pick(rows, model="old_locked", input="clean_reference", subset="affected_rows")
    raw = pick(rows, scenario="clean_test", model="old_locked", input="raw", subset="all_test")
    sub = pick(rows, scenario="clean_test", model="old_locked", input="substituted", subset="all_test")
    guard(f(b["pooled_f1"]) > f(a["pooled_f1"]) and f(b["f1_min"]) > f(a["f1_min"]), "thay số không còn giúp")
    items.append(item(
        "Nhóm phân tích dữ liệu",
        "Luôn thay giờ bị cờ bằng số trạm ảo trước khi chạy cảnh báo",
        f"Trên giờ có lỗi giả lập, F1 cảnh báo tăng {vn(f(a['pooled_f1']), 3)} → {vn(f(b['pooled_f1']), 3)} "
        f"(sạch: {vn(f(c['pooled_f1']), 3)}); trên dữ liệu sạch gần như không đổi "
        f"({vn(f(raw['f1_mean']), 4)} → {vn(f(sub['f1_mean']), 4)}).",
        DOWNSTREAM,
        SURE,
    ))

    drift = reasons["causal|DRIFT"]
    expected = drift["matched_background"]["expected_share"]
    guard(abs(drift["share_virtual"] - expected) < 0.05, "đối chứng không còn ngang mức nền cho DRIFT")
    items.append(item(
        "Trung tâm quan trắc",
        "Đừng cử người sửa máy chỉ vì cờ “lệch dần”; đối chiếu trạm lân cận trước",
        f"Máy đối chứng chỉ đồng ý {pct(drift['share_virtual'], 0)} giờ lệch dần, ngang mức ngẫu nhiên "
        f"{pct(expected, 0)}.",
        WITNESS,
        SURE,
    ))

    rec = read_csv(IF_RECALL)
    spike = pick(rec, fault_type="SPIKE", detector="old_guardian")
    drift_r = pick(rec, fault_type="DRIFT", detector="old_guardian")
    guard(f(spike["recall_ci_hi"]) < 0.1, "bộ dò không còn bỏ sót lỗi nhảy")
    guard(f(drift_r["recall"]) <= f(drift_r["chance_hit_rate"]), "bộ dò bắt lệch dần hơn mức ngẫu nhiên")
    items.append(item(
        "Trung tâm quan trắc",
        "Giữ lịch hiệu chuẩn định kỳ; đừng chờ bộ dò báo lỗi nhảy vọt hay lệch dần",
        f"Trên lỗi giả lập, bộ dò chỉ bắt {pct(f(spike['recall']))} lỗi nhảy ×3–5 "
        f"({ci(f(spike['recall_ci_lo']), f(spike['recall_ci_hi']), 1, 100, sign=False)}%) và "
        f"{pct(f(drift_r['recall']), 0)} lỗi lệch dần, bằng mức trùng ngẫu nhiên.",
        IF_RECALL,
        SURE,
    ))

    cases = read_csv(BLIND_CASES)
    raters = [k for k in cases[0] if k.startswith("label_rater")]
    labelled = sum(1 for r in cases if all((r.get(k) or "").strip() for k in raters))
    if not (ART / BLIND_SCORES).is_file():
        items.append(item(
            "Nhóm phân tích dữ liệu",
            f"Cho {len(raters)} người chấm mù {len(cases)} ca trước khi công bố tỉ lệ cờ đúng",
            f"{len(cases)} ca đã xuất nhưng {labelled} ca có đủ nhãn, nên chưa có số nào về độ chính xác "
            "của cờ trên dữ liệu thật.",
            BLIND_CASES,
            SURE,
        ))
    return items


def flip() -> list[dict]:
    boot = read_json(FLIP_BOOT)
    cmp_ = boot["comparisons"]["v3_flip_minus_old_locked_histgb"]
    models = boot["models"]
    items = []

    on, f1 = cmp_["onsets_detected"], cmp_["f1"]
    guard(on["ci"][0] > 0, "mô hình mới không còn báo trước thêm rõ")
    f1_same = not excludes_zero(*f1["ci"])
    f1_text = "F1 tổng thể chưa khác" if f1_same else "F1 tổng thể khác rõ"
    items.append(item(
        "Chính quyền thành phố",
        "Chạy mô hình đổi trạng thái song song với mô hình cũ để báo sớm lúc ô nhiễm bắt đầu",
        f"Trên tập kiểm tra, mô hình mới báo trước thêm {vn(on['point'], 0)} lần ô nhiễm bắt đầu "
        f"({ci(*on['ci'], 0)}); {f1_text} ({ci(*f1['ci'], 1, 100, 'điểm')}).",
        FLIP_BOOT,
        SURE,
    ))

    fa = cmp_["false_alarms"]
    guard(fa["ci"][0] > 0, "báo nhầm không còn tăng rõ")
    items.append(item(
        "Trường học / người dân",
        "Chuẩn bị cho nhiều báo nhầm hơn khi nhận cảnh báo từ mô hình mới",
        f"Mô hình mới báo nhầm nhiều hơn {vn(fa['point'], 0)} giờ ({ci(*fa['ci'], 0)}): "
        f"{vn(models['v3_flip']['false_alarms']['point'], 0)} so với "
        f"{vn(models['old_locked_histgb']['false_alarms']['point'], 0)}.",
        FLIP_BOOT,
        SURE,
    ))

    down = cmp_["switch_down_accuracy"]
    guard(down["point"] < 0, "mô hình mới không còn kém ở giờ xuống")
    sure_down = excludes_zero(*down["ci"])
    tail = "kém rõ" if sure_down else "chưa đủ bằng chứng là kém, nhưng cũng không tốt hơn"
    items.append(item(
        "Chính quyền thành phố",
        "Báo “hết ô nhiễm” theo mô hình cũ, chưa theo mô hình mới",
        f"Ở giờ ô nhiễm kết thúc, mô hình mới đúng ít hơn {vn(-100 * down['point'])} điểm "
        f"({ci(*down['ci'], 1, 100)}): {tail}.",
        FLIP_BOOT,
        SURE if sure_down else HINT,
    ))

    rows = read_csv(DOWNSTREAM)
    a = pick(rows, model="h2_flip", input="corrupted", subset="affected_rows")
    b = pick(rows, model="h2_flip", input="substituted", subset="affected_rows")
    c = pick(rows, model="h2_flip", input="clean_reference", subset="affected_rows")
    guard(f(b["pooled_f1"]) > f(a["pooled_f1"]) and f(b["f1_min"]) > f(a["f1_min"]), "thay số không còn giúp H2")
    items.append(item(
        "Nhóm phân tích dữ liệu",
        "Luôn thay số đo hỏng bằng trạm ảo trước khi chạy mô hình mới",
        f"Trên giờ có lỗi giả lập, F1 của mô hình mới là {vn(f(a['pooled_f1']), 3)} nếu để số hỏng và "
        f"{vn(f(b['pooled_f1']), 3)} nếu thay (sạch: {vn(f(c['pooled_f1']), 3)}).",
        DOWNSTREAM,
        SURE,
    ))

    sen = read_json(FLIP_SENTINEL)
    d = sen["val_bootstrap"]["comparisons"]["v3_flip_sentinel_minus_v3_flip_base"]
    sw, fa2 = d["switch_accuracy"], d["false_alarms"]
    guard(sen["decision"]["decision"] == "KEEP_BASE" and sw["ci"][1] < 0, "trạm gác không còn làm mô hình 1 giờ kém đi")
    items.append(item(
        "Nhóm phân tích dữ liệu",
        "Đừng thêm nhóm trạm gác vào mô hình cảnh báo 1 giờ",
        f"Trên tập validation, thêm trạm gác làm tỉ lệ đúng ở giờ đổi trạng thái giảm "
        f"{vn(-100 * sw['point'])} điểm ({ci(*sw['ci'], 1, 100)}) và thêm {vn(fa2['point'], 0)} giờ báo nhầm.",
        FLIP_SENTINEL,
        SURE,
    ))
    return items


def forecast_day() -> list[dict]:
    base = [r for r in read_csv(H3_BASE_BOOT) if r["mode"] == "causal" and r["versus"] == "persistence"]
    horizons = sorted({int(r["horizon_h"]) for r in base})

    def row(h: int, metric: str) -> dict[str, str]:
        return pick(base, horizon_h=str(h), metric=metric)

    items = []

    # Longest run of horizons from the first where both macro-F1 and kappa beat persistence clearly.
    sure_h = None
    for h in horizons:
        if all(f(row(h, m)["ci_lo"]) > 0 for m in ("macro_f1", "kappa_qw")):
            sure_h = h
        else:
            break
    guard(sure_h is not None and sure_h > horizons[0], "không còn tầm nào chắc chắn hơn giữ nguyên")
    r = row(sure_h, "macro_f1")
    items.append(item(
        "Trường học / người dân",
        f"Dùng báo trước {horizons[0]}–{sure_h} giờ để sắp xếp hoạt động ngoài trời",
        f"Kể cả không có số trạm gác, ở tầm {sure_h} giờ mô hình đúng hơn cách “giữ nguyên như hiện tại”: "
        f"macro-F1 {vn(f(r['delta']), 3, True)} ({ci(f(r['ci_lo']), f(r['ci_hi']), 3)}).",
        H3_BASE_BOOT,
        SURE,
    ))

    lag = read_json(H3_LAG)
    shares = {int(k): v["share_of_lag0_macro_f1_gain"] for k, v in lag["lags"].items() if int(k) > 0}
    half = min(k for k, s in shares.items() if s <= 0.6)
    after = min(k for k in shares if k > half)
    guard(0.4 <= shares[half] <= 0.6, "trễ dữ liệu trạm gác không còn giữ khoảng một nửa lợi ích")
    hz = lag["horizon_h"]
    items.append(item(
        "Trung tâm quan trắc",
        f"Chỉ dùng tầm {hz} giờ khi số liệu trạm gác còn mới; trễ từ {half} giờ thì lợi ích chỉ còn khoảng một nửa",
        f"Ở tầm {hz} giờ, số trạm gác trễ {half} giờ giữ {pct(shares[half], 0)} lợi ích, trễ {after} giờ còn "
        f"{pct(shares[after], 0)}; mức tăng đo được chỉ là giới hạn trên.",
        H3_LAG,
        HINT,  # upper bound (ERA5 reanalysis), validation only
    ))

    weak = next((h for h in horizons if f(row(h, "macro_f1")["ci_lo"]) <= 0), None)
    guard(weak is not None, "không còn tầm nào chưa chắc khi thiếu trạm gác")
    prev = max(h for h in horizons if h < weak)
    w = row(weak, "macro_f1")
    items.append(item(
        "Nhóm phân tích dữ liệu",
        f"Khi thiếu số trạm gác, đừng báo trước quá {prev} giờ; cần lưu dự báo thời tiết để đi xa hơn",
        f"Không có trạm gác, ở tầm {weak} giờ mô hình chỉ hơn cách giữ nguyên {vn(f(w['delta']), 3, True)} "
        f"macro-F1 ({ci(f(w['ci_lo']), f(w['ci_hi']), 3)}): chưa đủ bằng chứng.",
        H3_BASE_BOOT,
        HINT,
    ))

    m = read_csv(H3_METRICS)
    h_max = max(int(x["horizon_h"]) for x in m)
    t = pick(m, horizon_h=str(h_max), mode="causal", split="test", chosen="True")
    red, yellow, orange = f(t["f1_level_3"]), f(t["f1_level_1"]), f(t["f1_level_2"])
    guard(red > max(yellow, orange), "mức Đỏ không còn đáng tin hơn Vàng/Cam")
    items.append(item(
        "Trường học / người dân",
        "Hành động theo báo mức Đỏ; coi Vàng và Cam là để tham khảo",
        f"Ở tầm {h_max} giờ, F1 của mức Đỏ là {vn(red, 2)}, của Vàng {vn(yellow, 2)}, của Cam chỉ {vn(orange, 2)}.",
        H3_METRICS,
        HINT,  # no interval per class; +sentinel run (upper bound)
    ))
    return items


BUILDERS = {
    "chinh-sach": policy,
    "nguoi-gac": guardian,
    "may-do-hong": sensor_fault,
    "doi-trang-thai": flip,
    "bao-truoc": forecast_day,
}


def build() -> dict:
    pages = {}
    for key, fn in BUILDERS.items():
        items = fn()
        assert 3 <= len(items) <= 5, (key, len(items))
        pages[key] = {"title": PAGE_TITLES[key], "items": items}
    return {
        "generated_by": "scripts/build_recommendations.py",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "strengths": {
            SURE: "khoảng tin cậy 95% không chứa 0, hoặc là số đếm rõ ràng",
            HINT: "khoảng tin cậy chứa 0, là giới hạn trên, hoặc chỉ một ca",
        },
        "pages": pages,
    }


def main() -> int:
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    n = sum(len(p["items"]) for p in data["pages"].values())
    print(f"wrote {OUT.relative_to(ROOT)}: {len(data['pages'])} pages, {n} items")
    return 0


if __name__ == "__main__":
    sys.exit(main())

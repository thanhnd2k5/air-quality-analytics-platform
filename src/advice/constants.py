"""Groups of people, their "unsafe" band, cut-off rules, the decision time, and the advice text.

FIXED BEFORE EVALUATION. Everything in this module was written before any cut-off,
validation score or test score of the advice feature was computed (plan v3, appendix
ideas 7 and 8). The cut-offs are later chosen on validation (2016 H1) by the rules below,
and test (2016 H2) is scored once with them. Do not edit these values after looking at
test numbers; a change needs a new decision note.

The level bands come from the H3 model (src/classification/multi_horizon.py,
LEVEL_EDGES): Xanh < 35, Vàng 35–75, Cam 75–115, Đỏ ≥ 115 µg/m³. They coincide with the
PM2.5 24-hour IAQI breakpoints of China's HJ 633-2012 (AQI 50 / 100 / 150), so
Xanh = level I "优", Vàng = II "良", Cam = III "轻度污染", Đỏ = IV and above.
Here they are applied to single hours, as in H3.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# ---------------------------------------------------------------------------
# Groups (fixed before evaluation)
# ---------------------------------------------------------------------------
RULE_MAX_F1 = "max_f1"
RULE_RECALL_FLOOR = "max_cut_with_recall"


@dataclass(frozen=True)
class Group:
    key: str
    label_vi: str
    # Lowest H3 level that counts as "Không an toàn" for this group (2 = Cam, 3 = Đỏ).
    unsafe_min_level: int
    rule: str
    # Only for RULE_RECALL_FLOOR: validation recall the chosen cut-off must keep.
    recall_target: float | None
    # Why this band / target, one line (for the decision note and the API).
    why_vi: str


GROUPS: tuple[Group, ...] = (
    Group(
        key="healthy",
        label_vi="Người khỏe mạnh",
        unsafe_min_level=3,
        rule=RULE_MAX_F1,
        recall_target=None,
        why_vi=(
            "HJ 633-2012 chỉ khuyên người bình thường giảm hoạt động ngoài trời từ mức IV (PM2.5 ≥ 115); "
            "báo nhầm và bỏ sót coi như nhau nên chọn ngưỡng có F1 cao nhất."
        ),
    ),
    Group(
        key="children",
        label_vi="Trẻ em",
        unsafe_min_level=2,
        rule=RULE_RECALL_FLOOR,
        recall_target=0.90,
        why_vi=(
            "HJ 633-2012 khuyên trẻ em giảm vận động mạnh, kéo dài ngoài trời từ mức III (PM2.5 ≥ 75); "
            "bỏ sót đắt hơn báo nhầm nên giữ bắt được ít nhất 90% giờ không an toàn trên validation."
        ),
    ),
    Group(
        key="elderly",
        label_vi="Người cao tuổi",
        unsafe_min_level=2,
        rule=RULE_RECALL_FLOOR,
        recall_target=0.90,
        why_vi=(
            "Cùng nhóm nhạy cảm với trẻ em trong HJ 633-2012 (từ mức III, PM2.5 ≥ 75); "
            "giữ bắt được ít nhất 90% giờ không an toàn trên validation."
        ),
    ),
    Group(
        key="asthma",
        label_vi="Người bị hen",
        unsafe_min_level=2,
        rule=RULE_RECALL_FLOOR,
        recall_target=0.95,
        why_vi=(
            "Người bệnh hô hấp thuộc nhóm nhạy cảm của HJ 633-2012 (từ mức III, PM2.5 ≥ 75); "
            "bỏ sót có thể gây lên cơn nên đòi bắt được ít nhất 95% giờ không an toàn, chấp nhận báo nhầm nhiều hơn."
        ),
    ),
)
GROUP_KEYS: tuple[str, ...] = tuple(g.key for g in GROUPS)
GROUP_BY_KEY = {g.key: g for g in GROUPS}

# Asthma keeps the ≥ 75 band (HJ 633 level III) rather than ≥ 35: level II "良" asks only
# "very few hypersensitive people" to reduce outdoor activity. That extra caution goes into
# the advice text at Vàng, and the stricter recall target, not into the band.

# ---------------------------------------------------------------------------
# Score and cut-off choice (validation only)
# ---------------------------------------------------------------------------
# P(unsafe) = sum of the level probabilities at or above the group's band. The probabilities
# are the smoothed strip (ps_level_k) because that is what /bao-truoc shows
# (model_lock.json strip.display_variant = "smoothed", chosen on validation for H3).
SCORE_VARIANT = "smoothed"
SCORE_PREFIX = {"smoothed": "ps_level_", "raw": "p_level_"}
N_LEVELS = 4
HORIZONS: tuple[int, ...] = (3, 6, 9, 12, 15, 18, 21, 24)

# A slot / hour is called "Không an toàn" when P(unsafe) >= cut.
CUT_GRID: tuple[float, ...] = tuple(np.round(np.arange(0.01, 1.0, 0.01), 2).tolist())
# Ties: max_f1 → the larger cut (fewer false alarms). Recall floor: the largest cut that
# keeps validation recall ≥ target. If no cut on the grid reaches the target, the smallest
# cut is used and the row is flagged target_reached = false.

# Simple baselines get the same rule and their own cut on validation, on PM2.5 (µg/m³).
PM_CUT_GRID: tuple[float, ...] = tuple(float(x) for x in range(5, 305, 5))
BASELINES: dict[str, str] = {
    "persistence_now": "Giữ mức lúc ra quyết định: PM2.5 lúc t ≥ ngưỡng thì báo không an toàn",
    "same_hour_today": "Giống cùng giờ hôm nay: PM2.5 lúc t+h−24 giờ (đã đo trước t) ≥ ngưỡng",
}
BASELINE_LABEL_VI = {
    "persistence_now": "giữ mức lúc 21:00",
    "same_hour_today": "giống cùng giờ hôm nay",
}

# ---------------------------------------------------------------------------
# Tomorrow's safe hours (fixed before evaluation)
# ---------------------------------------------------------------------------
# One bulletin every evening at 21:00 local time. Why 21:00: from that origin the H3 horizons
# +3 … +24 land on 00:00, 03:00, …, 21:00 of the next calendar day, so the eight 3-hour slots
# [00–03), [03–06), …, [21–24) cover exactly "ngày mai" without crossing midnight, and
# 21:00 is a natural time to plan the next day (school, exercise, errands). Only data up to
# 21:00 is used (H3 is causal at its origin).
DECISION_HOUR = 21
SLOT_HOURS = 3
# Slot for horizon h starts at the target hour (origin + h) and covers SLOT_HOURS hours.
# The model forecasts the first hour of the slot; the slot's true outcome is read from all
# its hours (primary: what a person outside for that slot would meet). A slot is "truly
# unsafe" if any observed hour in it is in the group's band, "truly safe" if at least
# MIN_OBSERVED_HOURS_IN_SLOT hours are observed and none is in the band, else unknown and
# left out of the scores. Secondary scores use the target hour only.
MIN_OBSERVED_HOURS_IN_SLOT = 2
TRUTH_SLOT = "slot"
TRUTH_TARGET_HOUR = "target_hour"
PRIMARY_TRUTH = TRUTH_SLOT

# ---------------------------------------------------------------------------
# Bootstrap (same convention as H3: 5-day blocks over all stations from TEST_START)
# ---------------------------------------------------------------------------
BLOCK_DAYS = 5
BOOTSTRAP_REPS = 1000
BOOTSTRAP_SEED = 42

# ---------------------------------------------------------------------------
# Advice text (plain Vietnamese, per group × level). Based only on public guidance:
#   HJ 633-2012 Table 2 (health effects and recommended measures per AQI level), and
#   US EPA AirNow "Air Quality Guide for Particle Pollution" (asthma action plan,
#   quick-relief medicine; watch for coughing / shortness of breath).
# Level index = H3 level (0 Xanh, 1 Vàng, 2 Cam, 3 Đỏ = HJ 633 level IV and above).
# ---------------------------------------------------------------------------
LEVEL_NAMES_VI = ("Xanh", "Vàng", "Cam", "Đỏ")
LEVEL_RANGES = ("< 35", "35–75", "75–115", "≥ 115")
HJ633_LEVEL = ("I (优)", "II (良)", "III (轻度污染)", "IV trở lên (中度污染 …)")

ADVICE_VI: dict[str, tuple[str, str, str, str]] = {
    "healthy": (
        "Không khí tốt. Hoạt động ngoài trời bình thường.",
        "Không khí chấp nhận được. Hoạt động ngoài trời bình thường.",
        "Có thể hơi khó chịu (cay mắt, rát họng). Vẫn ra ngoài được; thấy khó chịu thì giảm vận động mạnh.",
        "Nên giảm bớt hoạt động ngoài trời, nhất là vận động mạnh và kéo dài. Ô nhiễm càng nặng càng nên ở trong nhà.",
    ),
    "children": (
        "Không khí tốt. Trẻ chơi và học ngoài trời bình thường.",
        "Không khí chấp nhận được. Trẻ hoạt động bình thường.",
        "Cho trẻ giảm chạy nhảy, thể dục mạnh và kéo dài ngoài trời; nghỉ nhiều hơn.",
        "Tránh cho trẻ vận động mạnh, kéo dài ngoài trời; chuyển hoạt động vào trong nhà. Ô nhiễm nặng thì ở trong nhà.",
    ),
    "elderly": (
        "Không khí tốt. Đi bộ, tập thể dục ngoài trời bình thường.",
        "Không khí chấp nhận được. Hoạt động bình thường.",
        "Giảm tập thể dục mạnh, kéo dài ngoài trời. Người có bệnh tim, phổi nên để ý ho, khó thở.",
        "Tránh vận động mạnh, kéo dài ngoài trời; nên tập trong nhà. Ô nhiễm nặng thì ở trong nhà.",
    ),
    "asthma": (
        "Không khí tốt. Hoạt động ngoài trời bình thường.",
        "Đa số người vẫn bình thường. Nếu bạn rất nhạy với bụi, rút ngắn hoạt động ngoài trời và để ý ho, khó thở.",
        "Giảm vận động mạnh, kéo dài ngoài trời. Làm theo kế hoạch xử trí hen, mang theo thuốc cắt cơn.",
        "Tránh vận động ngoài trời, ở trong nhà khi có thể. Làm theo kế hoạch xử trí hen, mang theo thuốc cắt cơn.",
    ),
}
DISCLAIMER_VI = (
    "Thông tin chung dựa trên hướng dẫn công khai (HJ 633-2012, US EPA AirNow), không phải lời khuyên y tế. "
    "Người có bệnh nên làm theo chỉ dẫn của bác sĩ."
)
SAFE_MEANING_VI = (
    "\"An toàn\" nghĩa là dự báo dưới ngưỡng khuyến cáo của nhóm theo HJ 633-2012, không có nghĩa là không khí sạch: "
    "WHO (2021) khuyên trung bình 24 giờ không quá 15 µg/m³."
)
SOURCES: tuple[dict[str, str], ...] = (
    {
        "key": "hj633",
        "label": "HJ 633-2012 环境空气质量指数（AQI）技术规定（试行）, Bảng 2: ảnh hưởng sức khỏe và biện pháp khuyến nghị theo mức AQI",
        "note": "Mốc PM2.5 24 giờ 35 / 75 / 115 µg/m³ = AQI 50 / 100 / 150. Bản 2012 áp dụng cho giai đoạn dữ liệu 2013–2017; HJ 633-2026 thay thế từ 01/03/2026.",
    },
    {
        "key": "airnow",
        "label": "US EPA AirNow, Air Quality Guide for Particle Pollution",
        "note": "Câu cho người bị hen: làm theo kế hoạch xử trí hen, mang theo thuốc cắt cơn; để ý ho, khó thở. Mốc AQI của Mỹ khác mốc của HJ 633, nên chỉ dùng phần lời khuyên.",
    },
    {
        "key": "who",
        "label": "WHO global air quality guidelines (2021)",
        "note": "Mức khuyến nghị PM2.5 trung bình 24 giờ 15 µg/m³; dùng để nói rõ \"an toàn\" ở đây không phải là sạch.",
    },
)


def advice_level(pred_level: int, unsafe: bool, unsafe_min_level: int) -> int:
    """Level whose advice text is shown, kept consistent with the group's safe/unsafe call.

    Unsafe call → at least the group's band; safe call → at most one level below it.
    Otherwise the strip's predicted level.
    """
    lv = int(pred_level)
    if unsafe:
        return max(lv, unsafe_min_level)
    return min(lv, unsafe_min_level - 1)

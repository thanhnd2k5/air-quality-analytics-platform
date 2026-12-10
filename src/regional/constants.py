"""Sentinel points outside Beijing (plan v3 §5) and pre-registered rules.

Distance and bearing are computed from the Beijing centre (39.90°N, 116.40°E)
with the same great-circle helpers the upwind features use. Bearing is
degrees clockwise from north (315 = north-west).
"""

from __future__ import annotations

from dataclasses import dataclass

from src.forecasting.spatial_calendar import haversine_km
from src.forecasting.upwind import bearing_deg

GROUP_NAME = "Trạm gác ngoài Bắc Kinh"

BEIJING_CENTRE = (39.90, 116.40)

FETCH_START = "2013-03-01"
FETCH_END = "2017-02-28"
FETCH_TIMEZONE = "Asia/Shanghai"

# Order matters only for the request URL. boundary_layer_height is offered by
# the archive (ERA5) and was already fetched for the PBL ablation.
HOURLY_VARIABLES: tuple[str, ...] = (
    "pressure_msl",
    "temperature_2m",
    "dew_point_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_direction_10m",
    "precipitation",
    "boundary_layer_height",
)

RINGS = ("near", "far")


@dataclass(frozen=True)
class SentinelPoint:
    code: str
    name: str
    name_vi: str
    ring: str
    latitude: float
    longitude: float
    role: str
    optional: bool = False

    @property
    def distance_km(self) -> float:
        return float(haversine_km(BEIJING_CENTRE[0], BEIJING_CENTRE[1], self.latitude, self.longitude))

    @property
    def bearing_deg(self) -> float:
        return bearing_deg(BEIJING_CENTRE[0], BEIJING_CENTRE[1], self.latitude, self.longitude)


SENTINEL_POINTS: tuple[SentinelPoint, ...] = (
    SentinelPoint("zjk", "Zhangjiakou", "Trương Gia Khẩu", "near", 40.77, 114.88, "Đón không khí lạnh"),
    SentinelPoint("bd", "Baoding", "Bảo Định", "near", 38.87, 115.46, "Hướng khói bụi thổi lên"),
    SentinelPoint("tj", "Tianjin", "Thiên Tân", "near", 39.13, 117.20, "Hướng gió ẩm"),
    SentinelPoint(
        "cd", "Chengde", "Thừa Đức", "near", 40.95, 117.96,
        "Không khí lạnh đi đường đông bắc", optional=True,
    ),
    SentinelPoint("hh", "Hohhot", "Hohhot", "far", 40.84, 111.75, "Thấy không khí lạnh sớm hơn"),
    SentinelPoint(
        "eh", "Erenhot", "Erenhot", "far", 43.65, 111.98,
        "Thấy không khí lạnh sớm nhất, cho tầm 24 giờ",
    ),
    SentinelPoint(
        "sjz", "Shijiazhuang", "Thạch Gia Trang", "far", 38.04, 114.51,
        "Vùng công nghiệp, nguồn khói bụi", optional=True,
    ),
)

POINTS_BY_CODE = {p.code: p for p in SENTINEL_POINTS}

# Control, not part of the group: the same ERA5 variables at the Beijing centre.
# The ablation compares base+control with base+sentinels to tell "weather from
# outside the city" apart from "richer weather variables" (pressure, direction,
# BLH are not in FEATURE_COLS_V2).
CONTROL_POINT = SentinelPoint(
    "bjc", "Beijing centre", "Trung tâm Bắc Kinh", "control", BEIJING_CENTRE[0], BEIJING_CENTRE[1],
    "Đối chứng: cùng nguồn ERA5 nhưng ngay tại Bắc Kinh",
)

# North-west point per ring: used for the "minus Beijing" differences and the
# strong-north-wind flag.
NW_POINT_BY_RING = {"near": "zjk", "far": "eh"}

# Per-point columns after the u/v split (direction itself is not a feature).
POINT_VALUE_VARS: tuple[str, ...] = (
    "pressure_msl",
    "temperature_2m",
    "dew_point_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_u",
    "wind_v",
    "precipitation",
    "boundary_layer_height",
)
# Change over the last k hours: pressure rising, temperature and dew point falling.
CHANGE_VARS: tuple[str, ...] = ("pressure_msl", "temperature_2m", "dew_point_2m")
CHANGE_HOURS: tuple[int, ...] = (3, 6, 12)

# North-wind sector, meteorological "from" direction: 270–360° or 0–30°.
NORTH_SECTOR_FROM_DEG = 270.0
NORTH_SECTOR_TO_DEG = 30.0

# Strong-north-wind threshold, chosen on val only (scripts/run_regional_ablation.py).
# Rule: among val city-hours with city-mean PM2.5 ≥ 115 at t, pick the grid value
# whose flag at the near NW point best separates "city-mean PM2.5(t+12) < 115"
# (largest Youden J = TPR − FPR). Ties go to the smaller threshold.
NORTH_WIND_THRESHOLD_GRID_M_S: tuple[float, ...] = (2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0)
NORTH_WIND_SELECT_HORIZON = 12
# Used when no threshold has been chosen yet (tests, other pipelines before the
# ablation has run). The ablation writes the chosen value to its report.
DEFAULT_NORTH_WIND_THRESHOLD_M_S = 5.0

# What the H3a val-only ablation chose (artifacts/regional/ablation_report.json:
# north_wind_threshold_m_s = 2.0, far_ring_decision = KEEP_FAR). The downstream
# pipelines (H2 flip, H3b episode end) pass these explicitly; the default above
# stays 5.0 so the H3a code and its tests are unchanged. The downstream scripts
# stop if these differ from the report.
CHOSEN_NORTH_WIND_THRESHOLD_M_S = 2.0
CHOSEN_RINGS: tuple[str, ...] = ("near", "far")

# Standalone ablation (val only, test untouched).
ABLATION_HORIZONS: tuple[int, ...] = (6, 12, 24)
ABLATION_ALERT_THRESHOLD = 115.0
ABLATION_HISTGB_PARAMS = {
    "max_depth": 6,
    "max_iter": 150,
    "learning_rate": 0.08,
    "min_samples_leaf": 80,
    "l2_regularization": 0.1,
}
ABLATION_PRIMARY_METRIC = "average_precision"

# Far ring keep/drop, fixed before the ablation was run:
# keep the far ring only if, on val, adding it to the near ring raises average
# precision at every horizon ≥ 12 h AND the 95% paired day-block bootstrap
# interval of that gain is above zero at one or more of those horizons.
FAR_RING_MIN_HORIZON = 12

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

EpisodeEndStatus = Literal["in_episode", "run_too_short", "not_in_episode", "outside_data"]


class EpisodeEndProb(BaseModel):
    horizon_h: int
    p_ended: float


class EpisodeEndAnswer(BaseModel):
    """H3b: at hour `time`, how many more hours until PM2.5 at `station` drops below 115."""

    status: EpisodeEndStatus
    in_episode: bool
    message: str
    station_key: int
    station_name: str | None = None
    time: datetime
    threshold: float
    min_hours: int
    max_horizon_h: int
    model_version: str | None = None
    model_label: str | None = None
    pm25_used: float | None = None
    pm25_observed: float | None = None
    substituted: bool | None = None
    hours_so_far: int | None = None
    episode_start: datetime | None = None
    pred_median_h: int | None = None
    pred_lo_h: int | None = None
    pred_hi_h: int | None = None
    pred_median_beyond: bool | None = None
    pred_hi_beyond: bool | None = None
    km_median_h: int | None = None
    km_median_beyond: bool | None = None
    p_ended: list[EpisodeEndProb] = []
    reason_group: str | None = None
    reason_group_vi: str | None = None
    reason_vi: str | None = None
    reason_contribution_h: float | None = None
    actual_remaining_h: int | None = None
    censored: bool | None = None
    censor_reason: str | None = None
    known_ongoing_h: int | None = None


class EpisodeEndMetric(BaseModel):
    point: float | None = None
    ci_lo: float | None = None
    ci_hi: float | None = None


class EpisodeEndScores(BaseModel):
    c_index: EpisodeEndMetric
    brier_6h: EpisodeEndMetric
    brier_12h: EpisodeEndMetric
    brier_24h: EpisodeEndMetric
    median_abs_error_h: EpisodeEndMetric
    within_3h: EpisodeEndMetric


class EpisodeEndLevel(BaseModel):
    """One scoring view: station episodes, or city-wide episodes (one vote per episode)."""

    unit: str
    n_episodes: int
    n_hours: int
    model: EpisodeEndScores
    km: EpisodeEndScores
    model_minus_km: EpisodeEndScores


class EpisodeEndImportance(BaseModel):
    group: str
    group_vi: str
    drop_mean: float
    share: float


class EpisodeEndSummary(BaseModel):
    model_version: str
    model_label: str
    split: str
    threshold: float
    min_hours: int
    max_horizon_h: int
    within_hours: int
    station: EpisodeEndLevel
    city: EpisodeEndLevel
    importance: list[EpisodeEndImportance]
    top_group_vi: str | None = None

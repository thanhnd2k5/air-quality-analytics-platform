"""Khuyến nghị "nên làm gì" per page (read from artifacts/recommendations/recommendations.json)."""

from pydantic import BaseModel


class Recommendation(BaseModel):
    audience: str
    action: str
    reason: str
    source: str
    strength: str  # "chắc chắn" | "gợi ý"


class RecommendationPage(BaseModel):
    page: str
    title: str
    generated_at: str
    items: list[Recommendation]

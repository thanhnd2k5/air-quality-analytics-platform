"""Khuyến nghị "nên làm gì" for the analysis pages. Reads the JSON written by
scripts/build_recommendations.py into artifacts/recommendations; no database access."""

import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from app.artifacts import artifacts_path
from app.schemas.recommendations import Recommendation, RecommendationPage

router = APIRouter(prefix="/recommendations", tags=["recommendations"])

RECOMMENDATIONS = "recommendations/recommendations.json"
FILES = (RECOMMENDATIONS,)


@lru_cache(maxsize=4)
def _load(path: str, mtime_ns: int) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read() -> dict:
    path = artifacts_path() / RECOMMENDATIONS
    try:
        st = path.stat()
    except OSError:
        raise HTTPException(status_code=404, detail=f"Chưa có {RECOMMENDATIONS}: chạy scripts/build_recommendations.py.")
    return _load(str(path), st.st_mtime_ns)


@router.get("", response_model=RecommendationPage)
def recommendations(
    page: str = Query(..., description="chinh-sach | nguoi-gac | may-do-hong | doi-trang-thai | bao-truoc"),
) -> RecommendationPage:
    data = _read()
    pages = data["pages"]
    if page not in pages:
        raise HTTPException(status_code=404, detail=f"page phải là một trong {', '.join(pages)}.")
    p = pages[page]
    return RecommendationPage(
        page=page,
        title=p["title"],
        generated_at=data["generated_at"],
        items=[Recommendation(**it) for it in p["items"]],
    )

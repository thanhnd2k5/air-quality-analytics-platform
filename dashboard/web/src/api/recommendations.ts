import { apiGet } from './client'

// Khuyến nghị "nên làm gì" per page: /api/recommendations, read from
// artifacts/recommendations/recommendations.json (scripts/build_recommendations.py).

export type RecommendationPageKey = 'chinh-sach' | 'nguoi-gac' | 'may-do-hong' | 'doi-trang-thai' | 'bao-truoc'

export type Recommendation = {
  audience: string
  action: string
  reason: string
  source: string
  strength: 'chắc chắn' | 'gợi ý'
}

export type RecommendationPage = {
  page: RecommendationPageKey
  title: string
  generated_at: string
  items: Recommendation[]
}

export function fetchRecommendations(page: RecommendationPageKey) {
  return apiGet<RecommendationPage>(`/api/recommendations?page=${encodeURIComponent(page)}`)
}

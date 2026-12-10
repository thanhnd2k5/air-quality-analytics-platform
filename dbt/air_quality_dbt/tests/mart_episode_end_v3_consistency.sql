{{ config(tags=['v3_alerts']) }}
-- Fail on any row that breaks the H3b rules:
--   * episode rows: hours_so_far ≥ 3, probabilities in [0, 1] and non-decreasing in h,
--     lo ≤ median ≤ hi, a reason, and either an observed end or a censoring reason;
--   * short runs (1–2 hours ≥ 115): no model columns;
--   * PM2.5 used ≥ 115 everywhere; actual remaining ≥ 1 when known.
select station_key, event_time_local
from {{ ref('mart_episode_end_v3') }}
where pm25_used < 115
   or (in_episode and (
        hours_so_far < 3
        or p_end_1h < 0 or p_end_48h > 1
        or p_end_2h < p_end_1h or p_end_3h < p_end_2h or p_end_6h < p_end_3h
        or p_end_12h < p_end_6h or p_end_24h < p_end_12h or p_end_48h < p_end_24h
        or pred_lo_h > pred_median_h or pred_median_h > pred_hi_h
        or reason_group is null
        or end_observed is null
        or (end_observed and (actual_remaining_h is null or actual_remaining_h < 1))
        or (not end_observed and (actual_remaining_h is not null or censor_reason is null or known_ongoing_h is null))
   ))
   or (not in_episode and (hours_so_far not in (1, 2) or pred_median_h is not null or p_end_1h is not null))

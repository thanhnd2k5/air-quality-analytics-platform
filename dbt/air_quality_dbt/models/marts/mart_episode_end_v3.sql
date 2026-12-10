{{
    config(
        tags=['v3_alerts'],
        indexes=[{'columns': ['station_key', 'event_time_local'], 'unique': True}],
    )
}}
-- H3b: expected hours until PM2.5 drops below 115, per station × hour t (test split).
-- Grain: station_key × event_time_local. Source: staging.episode_end_v3_raw
-- (scripts/run_episode_end.py --stage load). PM2.5 is the H1 causal series (pm25_used).
-- in_episode = run of ≥ 115 has lasted ≥ 3 hours at t; otherwise the model columns are NULL.
-- p_end_<h>h = P(PM2.5 is below 115 at some hour in t+1 … t+h), non-decreasing in h.
-- actual_remaining_h is NULL when the end was not observed inside the test split
-- (censored: missing hour or end of 2016); known_ongoing_h then says how long it was seen ≥ 115.

select
    raw.station_key,
    station.station_name,
    raw.event_time_local,
    raw.split,
    raw.model_version,
    raw.main_model,
    raw.in_episode,
    raw.hours_so_far,
    raw.pm25_used,
    raw.pm25_observed,
    raw.substituted,
    raw.episode_id,
    raw.episode_start,
    raw.city_episode_id,
    raw.p_end_1h,
    raw.p_end_2h,
    raw.p_end_3h,
    raw.p_end_6h,
    raw.p_end_12h,
    raw.p_end_24h,
    raw.p_end_48h,
    raw.pred_median_h,
    raw.pred_lo_h,
    raw.pred_hi_h,
    raw.pred_median_beyond,
    raw.pred_hi_beyond,
    raw.pred_mean_h,
    raw.km_median_h,
    raw.km_median_beyond,
    raw.reason_group,
    raw.reason_group_vi,
    raw.reason_vi,
    raw.reason_contribution_h,
    raw.end_observed,
    raw.end_observed = false as censored,
    raw.censor_reason,
    raw.actual_remaining_h,
    raw.known_ongoing_h,
    case
        when raw.actual_remaining_h is null then null
        else abs(raw.pred_median_h - raw.actual_remaining_h)
    end as abs_error_h
from {{ source('episode_end_v3_staging', 'episode_end_v3_raw') }} as raw
inner join {{ ref('dim_station') }} as station
    on raw.station_key = station.station_key

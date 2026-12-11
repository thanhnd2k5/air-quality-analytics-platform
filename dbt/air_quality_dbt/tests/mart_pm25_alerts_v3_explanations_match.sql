{{ config(tags=['v3_alerts']) }}
-- Fail if an explained hour has no matching v3_horizons test row in mart_pm25_alerts_v3, if the
-- predicted level differs from the mart's raw model level (pred_level_raw), or if the hour does not have exactly 5 groups ranked 1..5
-- (6 groups ranked 1..6 when the strip uses the sentinel set, + "Trạm gác ngoài Bắc Kinh").
with hours as (
    select
        station_key,
        event_time_local,
        horizon_h,
        max(pred_level) as pred_level,
        min(pred_level) as pred_level_min,
        count(*) as group_count,
        count(distinct group_rank) as rank_count,
        min(group_rank) as rank_min,
        max(group_rank) as rank_max
    from {{ ref('mart_pm25_alert_v3_explanations') }}
    group by station_key, event_time_local, horizon_h
)

select
    hours.station_key,
    hours.event_time_local,
    hours.horizon_h
from hours
left join {{ ref('mart_pm25_alerts_v3') }} as mart
    on mart.station_key = hours.station_key
   and mart.event_time_local = hours.event_time_local
   and mart.horizon_h = hours.horizon_h
   and mart.model_version = 'v3_horizons'
where mart.station_key is null
   or mart.split <> 'test'
   or mart.pred_level_raw <> hours.pred_level
   or hours.pred_level <> hours.pred_level_min
   or hours.group_count not in (5, 6)
   or hours.rank_count <> hours.group_count
   or hours.rank_min <> 1
   or hours.rank_max <> hours.group_count

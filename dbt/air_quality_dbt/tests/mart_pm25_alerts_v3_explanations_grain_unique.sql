{{ config(tags=['v3_alerts']) }}
-- Fail if a station × origin hour × horizon × feature group appears twice in the explanations mart.
select
    station_key,
    event_time_local,
    horizon_h,
    group_code,
    count(*) as row_count
from {{ ref('mart_pm25_alert_v3_explanations') }}
group by station_key, event_time_local, horizon_h, group_code
having count(*) > 1

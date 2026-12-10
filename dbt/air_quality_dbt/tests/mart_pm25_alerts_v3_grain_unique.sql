{{ config(tags=['v3_alerts']) }}
-- Fail if a station × origin hour × horizon × model_version appears twice in the v3 alert mart.
select
    station_key,
    event_time_local,
    horizon_h,
    model_version,
    count(*) as row_count
from {{ ref('mart_pm25_alerts_v3') }}
group by station_key, event_time_local, horizon_h, model_version
having count(*) > 1

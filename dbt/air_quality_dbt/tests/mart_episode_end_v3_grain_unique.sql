{{ config(tags=['v3_alerts']) }}
-- Fail if a station × hour appears twice in the H3b mart.
select station_key, event_time_local, count(*) as row_count
from {{ ref('mart_episode_end_v3') }}
group by station_key, event_time_local
having count(*) > 1

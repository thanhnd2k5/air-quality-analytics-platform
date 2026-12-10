{{ config(tags=['v3_quality']) }}

-- Fail if dwh.fact_quality_alarm has more than one row per station × hour × reason × mode.
select
    station_key,
    event_time_local,
    reason_code,
    mode,
    count(*) as row_count
from {{ ref('fact_quality_alarm') }}
group by station_key, event_time_local, reason_code, mode
having count(*) > 1

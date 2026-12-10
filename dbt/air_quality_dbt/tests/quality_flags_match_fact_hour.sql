{{ config(tags=['v3_quality']) }}

-- Fail on any quality flag without a row in dwh.fact_air_quality_hourly (station_key +
-- event_time_local), or whose observed_pm25 is not the published reading of that hour.
select
    alarm.station_key,
    alarm.event_time_local,
    alarm.mode,
    alarm.reason_code,
    alarm.observed_pm25,
    fact.pm25_ug_m3,
    fact.station_key is null as missing_fact_row
from {{ ref('fact_quality_alarm') }} as alarm
left join {{ ref('fact_air_quality_hourly') }} as fact
    on alarm.station_key = fact.station_key
    and alarm.event_time_local = fact.event_time_local
where fact.station_key is null
    or alarm.observed_pm25 is distinct from fact.pm25_ug_m3::real

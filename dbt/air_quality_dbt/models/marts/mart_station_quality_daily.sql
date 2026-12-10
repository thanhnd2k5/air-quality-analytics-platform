{{ config(tags=['v3_quality']) }}

-- Grain: station × day × reason × mode (H1 station-quality monitor, plan v3 §3.5).
-- flag_hours: hours carrying that flag on that day.
-- alarm_episodes: distinct alarm episodes with an hour of this reason on that day (0 for the
-- soft PM25_GT_PM10 flag); an episode that crosses midnight counts on both days.
select
    alarm.station_key,
    station.station_name,
    alarm.date_key,
    day.date_day,
    day.year,
    day.month,
    alarm.mode,
    alarm.reason_code,
    reason.reason_name_vi,
    reason.is_alarm,
    reason.sort_order as reason_sort_order,
    count(*)::integer as flag_hours,
    (count(distinct alarm.alarm_episode_id) filter (where alarm.is_alarm))::integer as alarm_episodes,
    min(alarm.z) as min_z,
    max(alarm.z) as max_z,
    min(alarm.event_time_local) as first_flag_time,
    max(alarm.event_time_local) as last_flag_time
from {{ ref('fact_quality_alarm') }} as alarm
inner join {{ ref('dim_station') }} as station
    on alarm.station_key = station.station_key
inner join {{ ref('dim_date') }} as day
    on alarm.date_key = day.date_key
inner join {{ ref('dim_alarm_reason') }} as reason
    on alarm.reason_code = reason.reason_code
group by
    alarm.station_key,
    station.station_name,
    alarm.date_key,
    day.date_day,
    day.year,
    day.month,
    alarm.mode,
    alarm.reason_code,
    reason.reason_name_vi,
    reason.is_alarm,
    reason.sort_order

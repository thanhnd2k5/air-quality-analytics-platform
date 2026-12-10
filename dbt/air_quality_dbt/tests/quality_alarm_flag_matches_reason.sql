{{ config(tags=['v3_quality']) }}

-- Fail if a flag's is_alarm disagrees with its reason in dim_alarm_reason, or if an alarm
-- row has no alarm_episode_id.
select
    alarm.station_key,
    alarm.event_time_local,
    alarm.mode,
    alarm.reason_code,
    alarm.is_alarm,
    reason.is_alarm as reason_is_alarm,
    alarm.alarm_episode_id
from {{ ref('fact_quality_alarm') }} as alarm
inner join {{ ref('dim_alarm_reason') }} as reason
    on alarm.reason_code = reason.reason_code
where alarm.is_alarm <> reason.is_alarm
    or (alarm.is_alarm and alarm.alarm_episode_id is null)

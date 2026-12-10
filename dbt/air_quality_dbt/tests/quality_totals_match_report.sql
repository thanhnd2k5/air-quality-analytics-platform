{{ config(tags=['v3_quality']) }}

-- Fail on any total that differs from artifacts/quality/quality_report.json (section flags),
-- loaded into staging.station_quality_expected_raw by src/quality/persist.py.
-- Totals are recomputed from the published models, so a dropped or duplicated row shows here.
-- A metric on one side only also fails (full outer join).
with alarm as (
    select * from {{ ref('fact_quality_alarm') }}
),

audited as (
    select * from {{ ref('v_air_quality_hourly_audited') }}
),

actual as (
    select 'flag_rows' as metric, 'all' as mode, 'all' as reason_code, count(*)::bigint as actual_value
    from alarm
    union all
    select 'flag_rows', mode, reason_code, count(*)::bigint
    from alarm
    group by mode, reason_code
    union all
    select 'alarm_rows', mode, 'all', (count(*) filter (where is_alarm))::bigint
    from alarm
    group by mode
    union all
    select 'alarm_station_hours', mode, 'all',
        (count(distinct (station_key, event_time_local)) filter (where is_alarm))::bigint
    from alarm
    group by mode
    union all
    select 'alarm_episodes', mode, 'all', (count(distinct alarm_episode_id) filter (where is_alarm))::bigint
    from alarm
    group by mode
    union all
    select 'soft_rows', mode, 'all', (count(*) filter (where not is_alarm))::bigint
    from alarm
    group by mode
    union all
    select 'alarm_station_hours_2013_2016', mode, 'all',
        (count(distinct (station_key, event_time_local))
            filter (where is_alarm and event_time_local < '2017-01-01'))::bigint
    from alarm
    group by mode
    union all
    select 'alarm_episodes_2013_2016', mode, 'all',
        (count(distinct alarm_episode_id) filter (where is_alarm and event_time_local < '2017-01-01'))::bigint
    from alarm
    group by mode
    union all
    select 'virtual_rows', 'all', 'all', count(virtual_pm25)::bigint
    from audited
    union all
    select 'observed_station_hours', 'all', 'all', count(pm25_ug_m3)::bigint
    from audited
    union all
    select 'observed_station_hours_2013_2016', 'all', 'all', count(pm25_ug_m3)::bigint
    from audited
    where event_time_local < '2017-01-01'
    union all
    select 'substituted_station_hours', 'causal', 'all',
        (count(*) filter (where causal_alarm and pm25_used = virtual_pm25))::bigint
    from audited
),

expected as (
    select metric, mode, reason_code, expected_value, report_key
    from {{ source('quality_staging', 'station_quality_expected_raw') }}
)

select
    coalesce(expected.metric, actual.metric) as metric,
    coalesce(expected.mode, actual.mode) as mode,
    coalesce(expected.reason_code, actual.reason_code) as reason_code,
    expected.report_key,
    expected.expected_value,
    actual.actual_value
from expected
full outer join actual
    on expected.metric = actual.metric
    and expected.mode = actual.mode
    and expected.reason_code = actual.reason_code
where expected.expected_value is distinct from actual.actual_value

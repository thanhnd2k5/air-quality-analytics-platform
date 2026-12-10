{{ config(tags=['v3_quality']) }}

-- Fail if v_air_quality_hourly_audited does not hold exactly the fact's station-hours, if a
-- fact hour has no virtual-station row, or if the added columns disagree with each other:
-- causal_alarm <=> causal_reasons present, pm25_used = virtual on causal alarm hours and the
-- published pm25_ug_m3 otherwise (published reading untouched).
with counts as (
    select
        (select count(*) from {{ ref('fact_air_quality_hourly') }}) as fact_rows,
        (select count(*) from {{ ref('v_air_quality_hourly_audited') }}) as view_rows
),

bad_rows as (
    select
        station_key,
        event_time_local,
        case
            when virtual_pm25 is null then 'no virtual station row'
            when causal_alarm <> (causal_reasons is not null) then 'causal_alarm vs causal_reasons'
            when offline_alarm <> (offline_reasons is not null) then 'offline_alarm vs offline_reasons'
            when causal_alarm and pm25_used is distinct from virtual_pm25 then 'alarm hour not substituted'
            when not causal_alarm and pm25_used is distinct from pm25_ug_m3::real then 'reading changed'
        end as problem
    from {{ ref('v_air_quality_hourly_audited') }}
)

select null::integer as station_key, null::timestamp as event_time_local,
    'row count ' || view_rows || ' vs fact ' || fact_rows as problem
from counts
where view_rows <> fact_rows
union all
select station_key, event_time_local, problem
from bad_rows
where problem is not null

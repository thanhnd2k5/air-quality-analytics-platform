{{ config(tags=['v3_quality']) }}

-- Fail if mart_station_quality_daily repeats a station × day × reason × mode, or if its
-- flag_hours do not add up to the fact per station × reason × mode (no row lost in the joins).
with mart as (
    select station_key, reason_code, mode, sum(flag_hours)::bigint as mart_hours,
        count(*) as mart_rows,
        count(distinct date_key) as mart_days
    from {{ ref('mart_station_quality_daily') }}
    group by station_key, reason_code, mode
),

fact as (
    select station_key, reason_code, mode, count(*)::bigint as fact_hours,
        count(distinct date_key) as fact_days
    from {{ ref('fact_quality_alarm') }}
    group by station_key, reason_code, mode
)

select
    coalesce(mart.station_key, fact.station_key) as station_key,
    coalesce(mart.reason_code, fact.reason_code) as reason_code,
    coalesce(mart.mode, fact.mode) as mode,
    mart.mart_hours,
    fact.fact_hours,
    mart.mart_rows,
    mart.mart_days,
    fact.fact_days
from mart
full outer join fact
    on mart.station_key = fact.station_key
    and mart.reason_code = fact.reason_code
    and mart.mode = fact.mode
where mart.mart_hours is distinct from fact.fact_hours
    or mart.mart_rows <> mart.mart_days
    or mart.mart_days is distinct from fact.fact_days

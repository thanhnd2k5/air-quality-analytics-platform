{{ config(
    tags=['v3_quality'],
    indexes=[{'columns': ['station_key', 'event_time_local']}]
) }}

-- Grain: one flag per station × hour × reason × mode (H1 station-quality monitor, plan v3 §3.5).
-- Source: staging.station_quality_flags_raw (artifacts/quality/flags.parquet), every row kept:
-- alarms (is_alarm = true: SPIKE_DROP, SPIKE_UP, STUCK, DRIFT) and the soft PM25_GT_PM10 flag.
-- mode: causal (reads data at or before the hour, used for alerts) / offline (may read t+1, review only).
-- observed_pm25 is the published reading (equal to fact_air_quality_hourly.pm25_ug_m3, never overwritten);
-- virtual_pm25 is the virtual station estimated from the other 11 stations; z the standardised log gap.
-- alarm_episode_id numbers the runs of alarm hours per station and mode; NULL on soft-only hours.
-- Dimensions: dim_station, dim_date, dim_time, dim_alarm_reason.
select
    flag.station_key,
    to_char(flag.event_time_local, 'YYYYMMDD')::integer as date_key,
    extract(hour from flag.event_time_local)::integer as time_key,
    flag.event_time_local,
    flag.mode,
    flag.detector as reason_code,
    flag.detector,
    flag.is_alarm,
    flag.observed_pm25,
    flag.virtual_pm25,
    flag.z,
    flag.alarm_episode_id
from {{ source('quality_staging', 'station_quality_flags_raw') }} as flag

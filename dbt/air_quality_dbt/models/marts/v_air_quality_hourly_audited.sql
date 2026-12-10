{{ config(
    materialized='materialized_view',
    tags=['v3_quality'],
    indexes=[{'columns': ['station_key', 'event_time_local'], 'unique': True}]
) }}

-- Grain: station × hour, the same 420,768 rows as dwh.fact_air_quality_hourly (which is NOT modified).
-- Audited view of the published data (plan v3 §3.5): every fact column, then the H1 monitor beside it.
--   virtual_pm25 / quality_z      virtual station from the other 11 stations, standardised log gap
--   causal_alarm / causal_reasons the alerting monitor (data at or before the hour)
--   offline_alarm / offline_reasons  the review monitor (may read t+1)
--   pm25_gt_pm10_soft             soft flag, display only
--   pm25_used                     input for the alert models: virtual_pm25 on causal alarm hours,
--                                 else the published pm25_ug_m3 (NULL where no reading)
--   quality_status_causal         'nghi_hong' on causal alarm hours, else 'ok'
-- pm25_ug_m3 stays the published reading. A materialized view on the fact: when the fact is
-- rebuilt, dbt's drop ... cascade removes it; rebuild with `dbt run --select tag:v3_quality`.
with reasons as (
    select
        station_key,
        event_time_local,
        mode,
        string_agg(reason_code, ',' order by reason_code) filter (where is_alarm) as alarm_reasons,
        bool_or(reason_code = 'PM25_GT_PM10') as pm25_gt_pm10
    from {{ ref('fact_quality_alarm') }}
    group by station_key, event_time_local, mode
)

select
    fact.*,
    virt.virtual_pm25,
    virt.z as quality_z,
    coalesce(virt.alarm_causal, false) as causal_alarm,
    causal.alarm_reasons as causal_reasons,
    coalesce(virt.alarm_offline, false) as offline_alarm,
    offline.alarm_reasons as offline_reasons,
    coalesce(causal.pm25_gt_pm10, false) as pm25_gt_pm10_soft,
    virt.pm25_used,
    case when virt.alarm_causal then 'nghi_hong' else 'ok' end as quality_status_causal
from {{ ref('fact_air_quality_hourly') }} as fact
left join {{ source('quality_staging', 'station_quality_virtual_raw') }} as virt
    on fact.station_key = virt.station_key
    and fact.event_time_local = virt.event_time_local
left join reasons as causal
    on fact.station_key = causal.station_key
    and fact.event_time_local = causal.event_time_local
    and causal.mode = 'causal'
left join reasons as offline
    on fact.station_key = offline.station_key
    and fact.event_time_local = offline.event_time_local
    and offline.mode = 'offline'

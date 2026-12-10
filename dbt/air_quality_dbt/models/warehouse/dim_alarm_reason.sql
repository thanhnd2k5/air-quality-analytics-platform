{{ config(tags=['v3_quality']) }}

-- One row per reason the H1 station-quality monitor can give (plan v3 §3.5).
-- is_alarm = true: counted as an alarm and substituted by the virtual station downstream.
-- is_alarm = false: soft flag, display only (PM25_GT_PM10).
select
    reason_code,
    reason_name_vi,
    reason_description_vi,
    is_alarm,
    case reason_code
        when 'SPIKE_DROP' then 1
        when 'SPIKE_UP' then 2
        when 'STUCK' then 3
        when 'DRIFT' then 4
        else 9
    end as sort_order
from {{ ref('dim_alarm_reason_seed') }}

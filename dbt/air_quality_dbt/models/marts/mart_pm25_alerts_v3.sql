{{
    config(
        tags=['v3_alerts'],
        indexes=[
            {'columns': ['station_key', 'horizon_h', 'model_version', 'target_time_local']},
            {'columns': ['model_version', 'horizon_h', 'split']},
        ],
    )
}}
-- Grain: station × origin hour (event_time_local = t) × horizon_h × model_version.
-- Source: staging.pm25_alert_v3_predictions_raw (scripts/load_alerts_v3.py).
--   v1_locked   h = 1   published locked HistGB, same purged rows as v3_flip
--   v3_flip     h = 1   persistence + learned switch (H2)
--   v3_horizons h = 3, 6, …, 24  four-level model (H3), val + test; pred_level / p_level_* are
--               the strip the web shows (raw or smoothed, chosen on val), pred_level_raw the raw model
-- Levels on PM2.5 (µg/m³): 0 Xanh < 35, 1 Vàng 35–<75, 2 Cam 75–<115, 3 Đỏ ≥ 115.
-- outcome / persistence_outcome are TP/FP/FN/TN of the binary alert (≥ 115 at t+h), so the
-- confusion matrices are a GROUP BY. The persistence baseline is computed here from
-- PM2.5(t): its level is the level of PM2.5(t); its alert is PM2.5(t) ≥ persistence_cut
-- (the validation-chosen cut per horizon, see artifacts/classification_v3/horizons/model_lock.json).
-- switch_direction compares the side of 115 at t with the side at t+h: 'up' (an onset),
-- 'down', or 'stay'. At h = 1 these are the switch hours of the flip model.
{%- set level_names = ['Xanh', 'Vàng', 'Cam', 'Đỏ'] %}

with pred as (
    select
        raw.*,
        case
            when raw.pm25_ug_m3 < 35 then 0
            when raw.pm25_ug_m3 < 75 then 1
            when raw.pm25_ug_m3 < {{ var('pm25_episode_threshold') }} then 2
            else 3
        end as current_level,
        (raw.pm25_ug_m3 >= {{ var('pm25_episode_threshold') }})::int as current_alert_state,
        (raw.pm25_ug_m3 >= raw.persistence_cut)::int as persistence_alert
    from {{ source('alerts_v3_staging', 'pm25_alert_v3_predictions_raw') }} as raw
)

select
    pred.station_key,
    station.station_name,
    station.district,
    pred.event_time_local,
    pred.target_time_local,
    pred.split,
    pred.horizon_h,
    pred.model_version,
    pred.model_family,
    pred.pm25_ug_m3,
    pred.y_pm25_target,
    pred.current_level,
{%- for col in ['current_level', 'y_level', 'pred_level'] %}
    case {{ col }}
        {%- for name in level_names %}
        when {{ loop.index0 }} then '{{ name }}'
        {%- endfor %}
    end as {{ col }}_vi,
{%- endfor %}
    pred.y_level,
    pred.pred_level,
    pred.pred_level_raw,
    pred.p_level_0,
    pred.p_level_1,
    pred.p_level_2,
    pred.p_level_3,
    pred.y_alert,
    pred.pred_alert,
    pred.p_alert,
    pred.alert_cut,
    pred.s_t,
    pred.p_switch,
    case
        when pred.y_alert = 1 and pred.pred_alert = 1 then 'TP'
        when pred.y_alert = 0 and pred.pred_alert = 1 then 'FP'
        when pred.y_alert = 1 and pred.pred_alert = 0 then 'FN'
        else 'TN'
    end as outcome,
    case
        when pred.current_alert_state = 0 and pred.y_alert = 1 then 'up'
        when pred.current_alert_state = 1 and pred.y_alert = 0 then 'down'
        else 'stay'
    end as switch_direction,
    pred.current_alert_state = 0 and pred.y_alert = 1 as is_onset,
    pred.persistence_cut,
    pred.persistence_alert,
    case
        when pred.y_alert = 1 and pred.persistence_alert = 1 then 'TP'
        when pred.y_alert = 0 and pred.persistence_alert = 1 then 'FP'
        when pred.y_alert = 1 and pred.persistence_alert = 0 then 'FN'
        else 'TN'
    end as persistence_outcome,
    pred.current_level as persistence_level
from pred
inner join {{ ref('dim_station') }} as station
    on pred.station_key = station.station_key

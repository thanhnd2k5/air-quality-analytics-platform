{{
    config(
        tags=['v3_alerts'],
        indexes=[{'columns': ['station_key', 'horizon_h', 'event_time_local']}],
    )
}}
-- Grain: station × origin hour (event_time_local = t) × horizon_h × feature group.
-- Source: staging.pm25_alert_v3_explanations_raw (scripts/load_alerts_v3.py), precomputed by
-- src/classification/explain.py for the test hours that v3_horizons predicts Cam or Đỏ.
-- contribution_pp = p(x) − mean p(x with this group taken from 50 typical same-station,
-- same-season train rows), in percentage points of the target probability: P(Đỏ) when the
-- prediction is Đỏ, P(Cam or Đỏ) when it is Cam. Contributions are not additive.

select
    expl.station_key,
    station.station_name,
    station.district,
    expl.event_time_local,
    expl.target_time_local,
    expl.horizon_h,
    expl.model_version,
    expl.pred_level,
    expl.pred_level_vi,
    expl.p_red,
    expl.p_ge_cam,
    expl.target,
    expl.p_target,
    expl.group_code,
    expl.group_vi,
    expl.group_rank,
    expl.contribution_pp,
    expl.p_target_if_typical,
    expl.contribution_red_pp,
    expl.contribution_ge_cam_pp,
    expl.sentence_vi,
    expl.summary_vi
from {{ source('alerts_v3_staging', 'pm25_alert_v3_explanations_raw') }} as expl
inner join {{ ref('dim_station') }} as station
    on expl.station_key = station.station_key

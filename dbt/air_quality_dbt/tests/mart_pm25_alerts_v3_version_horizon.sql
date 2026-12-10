{{ config(tags=['v3_alerts']) }}
-- Fail on rows that break the shared schema of the v3 alert mart:
--   v1_locked / v3_flip only at h = 1, v3_horizons only at h = 3, 6, …, 24;
--   1 h rows carry s_t (= 1[PM2.5(t) ≥ 115]) and no level probabilities;
--   multi-hour rows carry a predicted level, a raw level and four level probabilities summing to 1;
--   p_alert in [0, 1]; target_time = origin + horizon; y_alert = 1[y_level = Đỏ].
select
    station_key,
    event_time_local,
    horizon_h,
    model_version
from {{ ref('mart_pm25_alerts_v3') }}
where (model_version in ('v1_locked', 'v3_flip') and horizon_h <> 1)
   or (model_version = 'v3_horizons' and horizon_h not in (3, 6, 9, 12, 15, 18, 21, 24))
   or (horizon_h = 1 and (s_t is null or s_t <> (pm25_ug_m3 >= {{ var('pm25_episode_threshold') }})::int or p_level_0 is not null or pred_level is not null or pred_level_raw is not null))
   or (horizon_h > 1 and (pred_level is null or pred_level_raw is null or p_level_0 is null or p_level_1 is null
                          or p_level_2 is null or p_level_3 is null
                          or abs(p_level_0 + p_level_1 + p_level_2 + p_level_3 - 1) > 1e-4))
   or (model_version = 'v3_flip' and p_switch is null)
   or p_alert < 0 or p_alert > 1
   or target_time_local <> event_time_local + horizon_h * interval '1 hour'
   or y_alert <> (y_level = 3)::int

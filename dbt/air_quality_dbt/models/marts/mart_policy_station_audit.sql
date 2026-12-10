-- Grain: pollutant × station_key (1..12). Station-level 2013 vs 2017 policy audit joined to dim_station.
select
    src.pollutant,
    src.station_key,
    st.station_name,
    st.district,
    st.latitude,
    st.longitude,
    src.observed_2013,
    src.observed_2017,
    src.norm_seasonal_2013,
    src.norm_seasonal_2017,
    src.met_anomaly_2013,
    src.met_anomaly_2017,
    src.obs_pct_change_2013_2017,
    src.norm_pct_change_2013_2017,
    src.met_bias_pct_points,
    src.edgar_total_2013,
    src.edgar_total_2017,
    src.edgar_pct_change_2013_2017
from {{ source('staging', 'policy_station_audit_raw') }} as src
inner join {{ ref('dim_station') }} as st
    on src.station_key = st.station_key

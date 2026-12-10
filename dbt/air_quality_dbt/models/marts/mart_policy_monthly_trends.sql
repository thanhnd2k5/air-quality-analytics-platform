-- Grain: pollutant × scope ('city' | 'station') × station_key (0=ALL) × year × month (2013–2017).
-- Source: staging.policy_monthly_trends_raw (Weather Normalization, 0% pollutant/EDGAR inputs).
select
    src.pollutant,
    src.scope,
    src.station_key,
    coalesce(st.station_name, src.station_name) as station_name,
    coalesce(st.district, src.district) as district,
    src.year,
    src.month,
    src.n_hours,
    src.observed,
    src.norm_seasonal,
    src.norm_full,
    src.met_anomaly,
    src.norm_ci95_low,
    src.norm_ci95_high,
    src.met_ci95_low,
    src.met_ci95_high,
    src.edgar_energy_ton,
    src.edgar_industry_ton,
    src.edgar_residential_ton,
    src.edgar_traffic_ton,
    src.edgar_key_total_ton,
    src.meic_industry,
    src.meic_heating,
    src.meic_power,
    src.meic_residential,
    src.meic_transportation,
    src.meic_emission
from {{ source('staging', 'policy_monthly_trends_raw') }} as src
left join {{ ref('dim_station') }} as st
    on src.station_key = st.station_key

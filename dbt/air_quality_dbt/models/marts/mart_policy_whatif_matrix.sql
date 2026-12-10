-- Grain: pollutant × scope × station_key (0=ALL) × emission_year × weather_year (5x5 counterfactuals).
select
    src.pollutant,
    src.scope,
    src.station_key,
    coalesce(st.station_name, src.station_name) as station_name,
    coalesce(st.district, src.district) as district,
    src.emission_year,
    src.weather_year,
    src.n_hours,
    src.observed_mean,
    src.model_actual_mean,
    src.counterfactual_mean,
    src.model_counterfactual_mean,
    src.delta_vs_actual,
    src.delta_pct_vs_actual,
    src.observed_hours_ge_115,
    src.counterfactual_hours_ge_115,
    src.delta_hours_ge_115,
    src.observed_hours_ge_75,
    src.counterfactual_hours_ge_75,
    src.delta_hours_ge_75
from {{ source('staging', 'policy_whatif_matrix_raw') }} as src
left join {{ ref('dim_station') }} as st
    on src.station_key = st.station_key

-- Fail if counterfactual diagonal (emission_year = weather_year) has non-zero delta.
select
    pollutant,
    scope,
    station_key,
    emission_year,
    weather_year,
    delta_vs_actual,
    delta_hours_ge_115
from {{ ref('mart_policy_whatif_matrix') }}
where emission_year = weather_year
  and (abs(delta_vs_actual) > 1e-4 or delta_hours_ge_115 <> 0)

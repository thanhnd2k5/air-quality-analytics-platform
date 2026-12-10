-- Fail if observed - norm_seasonal diverges from met_anomaly or CI bounds are inverted.
select
    pollutant,
    scope,
    station_key,
    year,
    month
from {{ ref('mart_policy_monthly_trends') }}
where abs((observed - norm_seasonal) - met_anomaly) > 1e-4
   or norm_ci95_low > norm_seasonal + 1e-4
   or norm_ci95_high < norm_seasonal - 1e-4

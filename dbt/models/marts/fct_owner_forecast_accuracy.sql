-- How good is the human (owner) forecast? ML forecasts are compared against this in Phase 5.
select
    f.origin_period,
    f.target_period,
    f.horizon_months,
    f.cost_center_id,
    f.owner_forecast,
    s.total_spend as actual_spend,
    f.owner_forecast - s.total_spend as forecast_error,
    abs(f.owner_forecast - s.total_spend) / nullif(s.total_spend, 0) as abs_pct_error,
    (f.owner_forecast - s.total_spend) / nullif(s.total_spend, 0) as pct_bias
from {{ ref('stg_forecast_submission') }} as f
inner join {{ ref('fct_spend_by_cost_center') }} as s
    on f.target_period = s.period and f.cost_center_id = s.cost_center_id

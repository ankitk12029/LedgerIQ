-- Splits a variance into volume (driver) and rate effects. They sum exactly to the variance.
--   payroll (6100, Salaries & Wages) by cost center: headcount x cost per head
--   product revenue (4000) company-wide: units x price
-- Other lines have no driver and are not decomposed here.
with payroll as (

    select
        'payroll_headcount' as bridge_type,
        v.period,
        v.account_id,
        v.cost_center_id,
        d.driver_name,
        v.actual_amount,
        v.budget_amount,
        d.actual_value as actual_driver,
        d.budget_value as budget_driver
    from {{ ref('fct_budget_vs_actual') }} as v
    inner join {{ ref('stg_driver') }} as d
        on v.period = d.period and v.cost_center_id = d.cost_center_id and d.driver_name = 'headcount'
    where v.account_id = 6100

),

revenue as (

    select
        'product_units' as bridge_type,
        v.period,
        v.account_id,
        v.cost_center_id,
        d.driver_name,
        v.actual_amount,
        v.budget_amount,
        d.actual_value as actual_driver,
        d.budget_value as budget_driver
    from {{ ref('fct_budget_vs_actual') }} as v
    inner join {{ ref('stg_driver') }} as d
        on v.period = d.period and d.cost_center_id is null and d.driver_name = 'units_sold'
    where v.account_id = 4000

),

unioned as (

    select * from payroll
    union all
    select * from revenue

),

rates as (

    select
        *,
        actual_amount / nullif(actual_driver, 0) as actual_rate,
        budget_amount / nullif(budget_driver, 0) as budget_rate
    from unioned

)

select
    bridge_type,
    period,
    account_id,
    cost_center_id,
    driver_name,
    actual_amount,
    budget_amount,
    actual_driver,
    budget_driver,
    actual_rate,
    budget_rate,
    (actual_driver - budget_driver) * budget_rate as volume_effect,
    (actual_rate - budget_rate) * actual_driver as rate_effect,
    actual_amount - budget_amount as variance_amount
from rates

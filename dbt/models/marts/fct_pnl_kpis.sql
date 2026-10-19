-- One row per period: revenue, gross profit, operating income and margins, actual and budget.
with p as (

    select
        period,
        fiscal_year,
        sum(case when pnl_group = 'Revenue' then actual_amount end) as revenue_actual,
        sum(case when pnl_group = 'Revenue' then budget_amount end) as revenue_budget,
        sum(case when pnl_group = 'COGS' then actual_amount end) as cogs_actual,
        sum(case when pnl_group = 'COGS' then budget_amount end) as cogs_budget,
        sum(case when pnl_group = 'Opex' then actual_amount end) as opex_actual,
        sum(case when pnl_group = 'Opex' then budget_amount end) as opex_budget
    from {{ ref('fct_pnl_monthly') }}
    group by period, fiscal_year

),

k as (

    select
        *,
        revenue_actual - cogs_actual as gross_profit_actual,
        revenue_budget - cogs_budget as gross_profit_budget,
        revenue_actual - cogs_actual - opex_actual as operating_income_actual,
        revenue_budget - cogs_budget - opex_budget as operating_income_budget
    from p

)

select
    *,
    case when revenue_actual = 0 then null else gross_profit_actual / revenue_actual end as gross_margin_pct_actual,
    case when revenue_budget = 0 then null else gross_profit_budget / revenue_budget end as gross_margin_pct_budget,
    case when revenue_actual = 0 then null else operating_income_actual / revenue_actual end as operating_margin_pct_actual,
    case when revenue_budget = 0 then null else operating_income_budget / revenue_budget end as operating_margin_pct_budget
from k

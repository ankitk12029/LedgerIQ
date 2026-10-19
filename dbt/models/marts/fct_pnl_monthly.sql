-- P&L by line and period, actual vs budget.
select
    period,
    fiscal_year,
    fiscal_quarter,
    pnl_group,
    pnl_line,
    min(favorable_direction) as favorable_direction,
    sum(actual_amount) as actual_amount,
    sum(budget_amount) as budget_amount,
    sum(variance_amount) as variance_amount
from {{ ref('fct_budget_vs_actual') }}
group by period, fiscal_year, fiscal_quarter, pnl_group, pnl_line

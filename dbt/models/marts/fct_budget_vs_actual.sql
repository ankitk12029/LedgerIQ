-- Plan vs actual at period x account x cost center. Revenue is planned company-wide (no cost center), and
-- expense lines with a missing cost center land in an 'Unassigned' row with no budget, so control gaps show up as variance.
with accounts as (

    select * from {{ ref('dim_account') }} where account_type in ('revenue', 'expense')

),

actuals as (

    select g.period, g.account_id, g.cost_center_id, sum(g.amount) as actual_amount
    from {{ ref('fct_gl_monthly') }} as g
    inner join accounts as a on g.account_id = a.account_id
    group by g.period, g.account_id, g.cost_center_id

),

budget as (

    select period, account_id, cost_center_id, sum(budget_amount) as budget_amount
    from {{ ref('stg_budget') }}
    group by period, account_id, cost_center_id

),

joined as (

    select
        coalesce(a.period, b.period) as period,
        coalesce(a.account_id, b.account_id) as account_id,
        coalesce(a.cost_center_id, b.cost_center_id) as cost_center_id,
        coalesce(a.actual_amount, 0) as actual_amount,
        coalesce(b.budget_amount, 0) as budget_amount
    from actuals as a
    full outer join budget as b
        on a.period = b.period
        and a.account_id = b.account_id
        and coalesce(a.cost_center_id, -1) = coalesce(b.cost_center_id, -1)

),

enriched as (

    select
        j.period,
        p.fiscal_year,
        p.fiscal_quarter,
        p.fiscal_month,
        j.account_id,
        a.account_name,
        a.pnl_group,
        a.pnl_line,
        a.favorable_direction,
        j.cost_center_id,
        coalesce(c.cost_center_name, 'Unassigned') as cost_center_name,
        coalesce(c.department, 'Unassigned') as department,
        coalesce(c.function_group, 'Unassigned') as function_group,
        j.actual_amount,
        j.budget_amount,
        j.actual_amount - j.budget_amount as variance_amount
    from joined as j
    inner join accounts as a on j.account_id = a.account_id
    inner join {{ ref('dim_period') }} as p on j.period = p.period
    left join {{ ref('dim_cost_center') }} as c on j.cost_center_id = c.cost_center_id

)

select
    *,
    case when budget_amount = 0 then null else variance_amount / budget_amount end as variance_pct,
    case when favorable_direction = 'higher' then variance_amount >= 0 else variance_amount <= 0 end as is_favorable,
    abs(variance_amount) >= greatest(abs(budget_amount) * {{ var('materiality_pct') }}, {{ var('materiality_floor') }}) as is_material,
    sum(actual_amount) over (
        partition by fiscal_year, account_id, cost_center_id order by period
        rows between unbounded preceding and current row
    ) as ytd_actual_amount,
    sum(budget_amount) over (
        partition by fiscal_year, account_id, cost_center_id order by period
        rows between unbounded preceding and current row
    ) as ytd_budget_amount
from enriched

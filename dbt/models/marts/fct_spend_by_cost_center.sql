-- Monthly expense by cost center. Input to the spend forecast; unassigned lines are excluded.
select
    g.period,
    p.period_start as month_start,
    p.fiscal_year,
    g.cost_center_id,
    c.department,
    c.function_group,
    sum(g.amount) as total_spend
from {{ ref('fct_gl_monthly') }} as g
inner join {{ ref('dim_account') }} as a on g.account_id = a.account_id
inner join {{ ref('dim_period') }} as p on g.period = p.period
inner join {{ ref('dim_cost_center') }} as c on g.cost_center_id = c.cost_center_id
where a.account_type = 'expense'
group by g.period, p.period_start, p.fiscal_year, g.cost_center_id, c.department, c.function_group

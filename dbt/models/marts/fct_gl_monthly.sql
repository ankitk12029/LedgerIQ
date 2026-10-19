-- Actuals by period, account and cost center in each account's natural sign
-- (revenue and liabilities = credit - debit; assets and expenses = debit - credit).
select
    g.period,
    g.account_id,
    g.cost_center_id,
    sum(case when a.account_type in ('revenue', 'liability') then g.credit - g.debit else g.debit - g.credit end) as amount,
    sum(g.debit) as total_debit,
    sum(g.credit) as total_credit,
    count(*) as line_count
from {{ ref('stg_gl_entry') }} as g
inner join {{ ref('stg_account') }} as a on g.account_id = a.account_id
group by g.period, g.account_id, g.cost_center_id

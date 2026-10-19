-- Total budget and actual in the variance mart must equal the staging totals. Hard failure.
with mart as (

    select sum(actual_amount) as actual_total, sum(budget_amount) as budget_total
    from {{ ref('fct_budget_vs_actual') }}

),

src as (

    select
        (select sum(budget_amount) from {{ ref('stg_budget') }}) as budget_total,
        (select sum(amount) from {{ ref('fct_gl_monthly') }} as g
            inner join {{ ref('dim_account') }} as a on g.account_id = a.account_id
            where a.account_type in ('revenue', 'expense')) as actual_total

)

select mart.actual_total, src.actual_total as src_actual, mart.budget_total, src.budget_total as src_budget
from mart cross join src
where abs(mart.actual_total - src.actual_total) > 0.01 or abs(mart.budget_total - src.budget_total) > 0.01

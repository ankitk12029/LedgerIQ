-- PUBLIC SEC annual KPIs per company and fiscal year. Margins are null where the company does not report the line
-- (MCD cost of revenue, NKE operating income).
with pivoted as (

    select
        company,
        fiscal_year,
        max(case when metric = 'revenue' then value end) as revenue,
        max(case when metric = 'cost_of_revenue' then value end) as cost_of_revenue,
        max(case when metric = 'operating_income' then value end) as operating_income,
        max(case when metric = 'net_income' then value end) as net_income,
        max(case when metric = 'assets' then value end) as assets,
        max(case when metric = 'liabilities' then value end) as liabilities
    from {{ ref('stg_sec_facts') }}
    group by company, fiscal_year

)

select
    *,
    (revenue - cost_of_revenue) / nullif(revenue, 0) as gross_margin_pct,
    operating_income / nullif(revenue, 0) as operating_margin_pct,
    net_income / nullif(revenue, 0) as net_margin_pct,
    revenue / nullif(assets, 0) as asset_turnover,
    liabilities / nullif(assets, 0) as liabilities_to_assets,
    revenue / nullif(lag(revenue) over (partition by company order by fiscal_year), 0) - 1 as revenue_growth_yoy
from pivoted

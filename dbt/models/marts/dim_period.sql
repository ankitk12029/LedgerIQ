select
    period,
    row_number() over (order by period) as period_seq,
    period_start,
    period_end,
    fiscal_year,
    fiscal_quarter,
    fiscal_month,
    close_date,
    is_closed
from {{ ref('stg_period') }}

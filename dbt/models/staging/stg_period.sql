with source as (

    select * from {{ source('raw', 'dim_period') }}

)

select
    period,
    period_start::date as period_start,
    period_end::date as period_end,
    fiscal_year::number(38,0) as fiscal_year,
    fiscal_month::number(38,0) as fiscal_month,
    fiscal_quarter::number(38,0) as fiscal_quarter,
    close_date::date as close_date,
    is_closed::boolean as is_closed
from source

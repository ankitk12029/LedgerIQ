with source as (

    select * from {{ source('raw', 'sec_facts') }}

)

select
    company,
    fiscal_year::number(38,0) as fiscal_year,
    metric,
    tag,
    value::number(18,2) as value,
    unit,
    period_end::date as period_end,
    accession
from source

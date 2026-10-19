with source as (

    select * from {{ source('raw', 'filing_chunks') }}

)

select
    chunk_id,
    company,
    fiscal_year::number(38,0) as fiscal_year,
    section,
    chunk_text
from source

with source as (

    select * from {{ source('raw', 'fct_gl_entry') }}

)

select
    entry_id::number(38,0) as entry_id,
    posting_ts::timestamp_ntz as posting_ts,
    period,
    account_id::number(38,0) as account_id,
    cost_center_id::number(38,0) as cost_center_id,
    debit::number(18,2) as debit,
    credit::number(18,2) as credit,
    source_doc_id,
    source_system
from source

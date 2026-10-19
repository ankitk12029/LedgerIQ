with source as (

    select * from {{ source('raw', 'fct_ap_invoice') }}

)

select
    invoice_id,
    vendor_id,
    invoice_date::date as invoice_date,
    due_date::date as due_date,
    amount::number(18,2) as amount,
    status,
    gl_entry_id::number(38,0) as gl_entry_id
from source

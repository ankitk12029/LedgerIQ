with source as (

    select * from {{ source('raw', 'fct_ar_invoice') }}

)

select
    invoice_id,
    customer_id,
    invoice_date::date as invoice_date,
    due_date::date as due_date,
    amount::number(18,2) as amount,
    paid_amount::number(18,2) as paid_amount,
    status
from source

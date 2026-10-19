with source as (

    select * from {{ source('raw', 'dim_vendor') }}

)

select
    vendor_id,
    name as vendor_name,
    category as vendor_category,
    payment_terms,
    bank_account
from source

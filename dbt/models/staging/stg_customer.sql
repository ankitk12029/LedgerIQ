with source as (

    select * from {{ source('raw', 'dim_customer') }}

)

select
    customer_id,
    name as customer_name,
    segment
from source

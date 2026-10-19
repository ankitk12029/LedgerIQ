with source as (

    select * from {{ source('raw', 'dim_account') }}

)

select
    account_id::number(38,0) as account_id,
    account_name,
    account_type,
    cost_category
from source

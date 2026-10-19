with source as (

    select * from {{ source('raw', 'fct_driver') }}

)

select
    period,
    cost_center_id::number(38,0) as cost_center_id,
    driver_name,
    actual_value::number(18,2) as actual_value,
    budget_value::number(18,2) as budget_value
from source

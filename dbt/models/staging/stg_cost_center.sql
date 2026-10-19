with source as (

    select * from {{ source('raw', 'dim_cost_center') }}

)

select
    cost_center_id::number(38,0) as cost_center_id,
    name as cost_center_name,
    region
from source

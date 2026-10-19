with source as (

    select * from {{ source('raw', 'dim_cost_center_hierarchy') }}

)

select
    cost_center_id::number(38,0) as cost_center_id,
    department,
    function_group,
    region
from source

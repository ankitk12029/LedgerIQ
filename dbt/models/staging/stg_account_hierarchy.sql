with source as (

    select * from {{ source('raw', 'dim_account_hierarchy') }}

)

select
    account_id::number(38,0) as account_id,
    statement,
    pnl_group,
    pnl_line,
    pnl_line_order::number(38,0) as pnl_line_order,
    favorable_direction
from source

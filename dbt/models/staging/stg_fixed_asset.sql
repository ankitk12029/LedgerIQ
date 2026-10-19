with source as (

    select * from {{ source('raw', 'fct_fixed_asset') }}

)

select
    asset_id,
    in_service_date::date as in_service_date,
    cost::number(18,2) as cost,
    useful_life_months::number(38,0) as useful_life_months,
    depreciation_method
from source

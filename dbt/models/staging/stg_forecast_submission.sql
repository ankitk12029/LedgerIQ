with source as (

    select * from {{ source('raw', 'fct_forecast_submission') }}

)

select
    origin_period,
    target_period,
    horizon_months::number(38,0) as horizon_months,
    cost_center_id::number(38,0) as cost_center_id,
    owner_forecast::number(18,2) as owner_forecast,
    submitted_on::date as submitted_on
from source

with source as (

    select * from {{ source('raw', 'fct_budget') }}

)

select
    budget_id::number(38,0) as budget_id,
    period,
    account_id::number(38,0) as account_id,
    cost_center_id::number(38,0) as cost_center_id,
    budget_amount::number(18,2) as budget_amount,
    version as budget_version,
    approved_on::date as approved_on
from source

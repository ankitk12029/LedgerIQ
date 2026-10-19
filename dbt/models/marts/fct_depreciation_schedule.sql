-- Monthly depreciation per asset for the periods in the data window.
-- straight_line: cost / life. declining_balance: monthly rate = 2 / life, applied to remaining book value.
-- The generator's GL depreciation entries are independent of the asset register, so this does not reconcile to account 6800.
with scheduled as (

    select
        a.asset_id,
        p.period,
        a.cost,
        a.useful_life_months,
        a.depreciation_method,
        datediff('month', date_trunc('month', a.in_service_date), p.period_start) as month_index
    from {{ ref('stg_fixed_asset') }} as a
    cross join {{ ref('stg_period') }} as p

),

live as (

    select * from scheduled where month_index >= 0 and month_index < useful_life_months

)

select
    asset_id,
    period,
    depreciation_method,
    month_index,
    round(
        case
            when depreciation_method = 'straight_line' then cost / useful_life_months
            else cost * power(1 - 2.0 / useful_life_months, month_index) * (2.0 / useful_life_months)
        end, 2
    ) as depreciation_amount,
    round(
        case
            when depreciation_method = 'straight_line' then cost * (month_index + 1) / useful_life_months
            else cost * (1 - power(1 - 2.0 / useful_life_months, month_index + 1))
        end, 2
    ) as accumulated_depreciation,
    round(
        case
            when depreciation_method = 'straight_line' then cost - cost * (month_index + 1) / useful_life_months
            else cost * power(1 - 2.0 / useful_life_months, month_index + 1)
        end, 2
    ) as net_book_value
from live

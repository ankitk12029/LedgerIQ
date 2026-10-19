-- DSO and DPO at the as-of date using trailing-90-day billings and purchases (count-back method).
with as_of as (

    select max(close_date) + 1 as as_of_date from {{ ref('stg_period') }}

),

ar as (

    select sum(open_amount) as ar_open_balance from {{ ref('fct_ar_aging') }}

),

ap as (

    select sum(open_amount) as ap_open_balance from {{ ref('fct_ap_aging') }}

),

billings as (

    select sum(i.amount) as ar_billings_90d
    from {{ ref('stg_ar_invoice') }} as i cross join as_of as o
    where i.invoice_date > o.as_of_date - 90

),

purchases as (

    select sum(i.amount) as ap_purchases_90d
    from {{ ref('stg_ap_invoice') }} as i cross join as_of as o
    where i.invoice_date > o.as_of_date - 90

)

select
    o.as_of_date,
    ar.ar_open_balance,
    ap.ap_open_balance,
    billings.ar_billings_90d,
    purchases.ap_purchases_90d,
    ar.ar_open_balance / nullif(billings.ar_billings_90d, 0) * 90 as dso_days,
    ap.ap_open_balance / nullif(purchases.ap_purchases_90d, 0) * 90 as dpo_days
from as_of as o cross join ar cross join ap cross join billings cross join purchases

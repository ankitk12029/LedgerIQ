-- Open AP invoices aged by days past due at the as-of date (the day after the last close).
with as_of as (

    select max(close_date) + 1 as as_of_date from {{ ref('stg_period') }}

),

open_items as (

    select
        i.invoice_id,
        i.vendor_id,
        v.vendor_name,
        v.vendor_category,
        i.invoice_date,
        i.due_date,
        i.amount as open_amount,
        o.as_of_date,
        datediff('day', i.due_date, o.as_of_date) as days_past_due
    from {{ ref('stg_ap_invoice') }} as i
    inner join {{ ref('stg_vendor') }} as v on i.vendor_id = v.vendor_id
    cross join as_of as o
    where i.status = 'open'

)

select
    *,
    case
        when days_past_due <= 0 then 'Current'
        when days_past_due <= 30 then '1-30'
        when days_past_due <= 60 then '31-60'
        when days_past_due <= 90 then '61-90'
        else '90+'
    end as aging_bucket,
    case
        when days_past_due <= 0 then 1
        when days_past_due <= 30 then 2
        when days_past_due <= 60 then 3
        when days_past_due <= 90 then 4
        else 5
    end as bucket_order
from open_items

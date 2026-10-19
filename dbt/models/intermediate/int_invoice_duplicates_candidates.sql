-- Same vendor and amount within N days. The later invoice id is the suspected duplicate.
select
    a.invoice_id,
    min(b.invoice_id) as matched_invoice_id,
    a.vendor_id,
    a.amount,
    a.invoice_date,
    min(b.invoice_date) as matched_invoice_date,
    count(*) as candidate_count
from {{ ref('stg_ap_invoice') }} as a
inner join {{ ref('stg_ap_invoice') }} as b
    on a.vendor_id = b.vendor_id
    and a.amount = b.amount
    and a.invoice_id > b.invoice_id
    and abs(datediff('day', a.invoice_date, b.invoice_date)) <= {{ var('duplicate_window_days') }}
group by a.invoice_id, a.vendor_id, a.amount, a.invoice_date

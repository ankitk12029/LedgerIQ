-- AP subledger vs the linked GL debit line. Unlinked invoices count as mismatches.
select
    a.invoice_id,
    a.vendor_id,
    a.invoice_date,
    a.amount as invoice_amount,
    a.gl_entry_id,
    g.debit as gl_amount,
    round(g.debit - a.amount, 2) as difference,
    g.entry_id is null as is_unlinked,
    coalesce(abs(g.debit - a.amount) > {{ var('ap_gl_tolerance') }}, true) as is_mismatch
from {{ ref('stg_ap_invoice') }} as a
left join {{ ref('stg_gl_entry') }} as g
    on a.gl_entry_id = g.entry_id

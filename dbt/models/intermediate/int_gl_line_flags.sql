-- One row per GL line with every rule-based exception flag. Feeds the anomaly queue and close health.
select
    g.entry_id,
    g.source_doc_id,
    g.source_system,
    g.period,
    g.account_id,
    g.cost_center_id,
    g.debit,
    g.credit,
    a.account_type,
    (a.account_type = 'expense' and g.debit > 0 and g.cost_center_id is null) as is_missing_cost_center,
    coalesce(c.is_late_posting, false) as is_late_posting,
    coalesce(r.is_mismatch, false) as is_ap_gl_mismatch,
    not coalesce(b.is_balanced, false) as is_unbalanced_doc
from {{ ref('stg_gl_entry') }} as g
left join {{ ref('stg_account') }} as a on g.account_id = a.account_id
left join {{ ref('int_period_close_flags') }} as c on g.entry_id = c.entry_id
left join {{ ref('int_ap_gl_reconciliation') }} as r on g.source_doc_id = r.invoice_id
left join {{ ref('int_gl_doc_balance') }} as b on g.source_doc_id = b.source_doc_id

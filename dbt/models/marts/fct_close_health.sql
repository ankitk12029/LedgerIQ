-- Per period: exception counts from the rule layer. Seeded defects show up here by design.
with lines as (

    select
        period,
        count(*) as gl_lines,
        sum(case when is_late_posting then 1 else 0 end) as late_posting_lines,
        sum(case when is_missing_cost_center then 1 else 0 end) as missing_cost_center_lines,
        sum(case when is_ap_gl_mismatch then 1 else 0 end) as ap_gl_mismatch_lines,
        sum(case when is_unbalanced_doc then 1 else 0 end) as unbalanced_doc_lines
    from {{ ref('int_gl_line_flags') }}
    group by period

),

dups as (

    select p.period, count(*) as duplicate_invoice_candidates
    from {{ ref('int_invoice_duplicates_candidates') }} as d
    inner join {{ ref('dim_period') }} as p on d.invoice_date between p.period_start and p.period_end
    group by p.period

)

select
    p.period,
    p.fiscal_year,
    p.close_date,
    l.gl_lines,
    l.late_posting_lines,
    l.missing_cost_center_lines,
    l.ap_gl_mismatch_lines,
    l.unbalanced_doc_lines,
    coalesce(d.duplicate_invoice_candidates, 0) as duplicate_invoice_candidates,
    l.late_posting_lines + l.missing_cost_center_lines + l.ap_gl_mismatch_lines + l.unbalanced_doc_lines
        + coalesce(d.duplicate_invoice_candidates, 0) as exceptions_total
from {{ ref('dim_period') }} as p
left join lines as l on p.period = l.period
left join dups as d on p.period = d.period

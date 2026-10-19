-- One row per GL document: do debits equal credits?
select
    source_doc_id,
    source_system,
    count(*) as line_count,
    sum(debit) as total_debit,
    sum(credit) as total_credit,
    round(sum(debit) - sum(credit), 2) as difference,
    abs(sum(debit) - sum(credit)) <= 0.005 as is_balanced
from {{ ref('stg_gl_entry') }}
group by source_doc_id, source_system

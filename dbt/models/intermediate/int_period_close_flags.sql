-- One row per GL line: was it posted after the period close date?
with gl as (

    select entry_id, source_doc_id, period, posting_ts, cast(posting_ts as date) as posting_date
    from {{ ref('stg_gl_entry') }}

)

select
    gl.entry_id,
    gl.source_doc_id,
    gl.period,
    gl.posting_ts,
    p.close_date,
    greatest(datediff('day', p.close_date, gl.posting_date), 0) as days_after_close,
    coalesce(gl.posting_date > p.close_date, false) as is_late_posting
from gl
left join {{ ref('stg_period') }} as p
    on gl.period = p.period

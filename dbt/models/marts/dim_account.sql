select
    a.account_id,
    a.account_name,
    a.account_type,
    a.cost_category,
    h.statement,
    h.pnl_group,
    h.pnl_line,
    h.pnl_line_order,
    h.favorable_direction
from {{ ref('stg_account') }} as a
left join {{ ref('stg_account_hierarchy') }} as h on a.account_id = h.account_id

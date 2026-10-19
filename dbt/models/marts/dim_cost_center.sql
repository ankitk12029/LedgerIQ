select
    c.cost_center_id,
    c.cost_center_name,
    h.department,
    h.function_group,
    c.region
from {{ ref('stg_cost_center') }} as c
left join {{ ref('stg_cost_center_hierarchy') }} as h on c.cost_center_id = h.cost_center_id

-- Every account posted in the GL needs a P&L / balance-sheet mapping. Hard failure.
select distinct g.account_id
from {{ ref('stg_gl_entry') }} as g
left join {{ ref('stg_account_hierarchy') }} as h on g.account_id = h.account_id
where h.account_id is null

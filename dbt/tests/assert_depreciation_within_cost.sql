-- Accumulated depreciation can never exceed asset cost. Hard failure.
select s.asset_id, s.period, s.accumulated_depreciation, a.cost
from {{ ref('fct_depreciation_schedule') }} as s
inner join {{ ref('stg_fixed_asset') }} as a on s.asset_id = a.asset_id
where s.accumulated_depreciation > a.cost + 0.01

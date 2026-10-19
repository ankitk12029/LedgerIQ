{{ config(severity='warn') }}
-- AP invoice amount must equal its linked GL amount within the tolerance. Warn: the data contains seeded mismatches.
select * from {{ ref('int_ap_gl_reconciliation') }} where is_mismatch

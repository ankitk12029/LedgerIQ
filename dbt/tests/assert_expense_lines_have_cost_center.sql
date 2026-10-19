{{ config(severity='warn') }}
-- Expense debit lines must carry a cost center. Warn: seeded missing cost centers exist.
select * from {{ ref('int_gl_line_flags') }} where is_missing_cost_center

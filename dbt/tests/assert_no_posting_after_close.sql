{{ config(severity='warn') }}
-- No GL line may post after its period close date. Warn: the data contains seeded out-of-period postings.
select * from {{ ref('int_period_close_flags') }} where is_late_posting

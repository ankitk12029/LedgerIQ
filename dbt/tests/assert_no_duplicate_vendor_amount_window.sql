{{ config(severity='warn') }}
-- No two invoices from one vendor with the same amount within the duplicate window. Warn: seeded duplicates exist.
select * from {{ ref('int_invoice_duplicates_candidates') }}

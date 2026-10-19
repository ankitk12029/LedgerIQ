select vendor_id, vendor_name, vendor_category, payment_terms, bank_account
from {{ ref('stg_vendor') }}

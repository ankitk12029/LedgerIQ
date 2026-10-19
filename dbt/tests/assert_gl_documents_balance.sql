-- Every GL document must have debits equal to credits. Hard failure.
select * from {{ ref('int_gl_doc_balance') }} where not is_balanced

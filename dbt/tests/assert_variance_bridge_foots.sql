-- Volume + rate effects must equal the variance. Hard failure.
select *
from {{ ref('fct_variance_bridge') }}
where abs(volume_effect + rate_effect - variance_amount) > 0.01

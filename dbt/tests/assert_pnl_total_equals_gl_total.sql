-- The P&L mart must tie to the GL by period (guards against join fan-out or dropped rows). Hard failure.
with gl as (

    select g.period, sum(g.amount * case when a.account_type = 'revenue' then 1 else -1 end) as gl_net
    from {{ ref('fct_gl_monthly') }} as g
    inner join {{ ref('dim_account') }} as a on g.account_id = a.account_id
    where a.account_type in ('revenue', 'expense')
    group by g.period

),

pnl as (

    select period, sum(actual_amount * case when pnl_group = 'Revenue' then 1 else -1 end) as pnl_net
    from {{ ref('fct_pnl_monthly') }}
    group by period

)

select gl.period, gl.gl_net, pnl.pnl_net
from gl
left join pnl on gl.period = pnl.period
where pnl.pnl_net is null or abs(gl.gl_net - pnl.pnl_net) > 0.01

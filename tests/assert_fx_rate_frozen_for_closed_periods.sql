-- A closed month must still be reported at the rate version frozen when it
-- closed. If a later version leaked into the effective rate, a reported
-- quarter has been restated by an FX publication rather than by a decision.
select f.rate_month, f.currency, f.effective_version, c.fx_rate_version_at_close
from {{ ref('int_fx_effective') }} f
join {{ source('raw', 'close_periods') }} c
  on c.period_month = f.rate_month
where c.status = 'closed'
  and f.effective_version > coalesce(c.fx_rate_version_at_close, 1)

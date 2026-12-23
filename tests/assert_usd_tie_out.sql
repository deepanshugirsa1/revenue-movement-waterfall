-- The tie-out has to survive conversion. Where local currency ties, USD must
-- tie too: same grain, same integer rule, same rate version on both sides.
-- A float rate, or a rate taken at report time instead of period time, breaks
-- this and nothing else on the page would notice.
select customer_id, month, billing_currency,
       variance_cents, variance_usd_cents
from {{ ref('fct_revenue_reconciliation') }}
where variance_cents = 0
  and variance_usd_cents <> 0

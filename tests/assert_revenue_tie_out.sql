-- Recognized invoice revenue must tie to expected billing to the cent, for
-- every customer-month, unless the variance carries a documented reason.
select customer_id, month, expected_cents, recognized_cents, variance_cents
from {{ ref('fct_revenue_reconciliation') }}
where variance_reason = 'unexplained'

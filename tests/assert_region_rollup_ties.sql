-- The global number must be the sum of the regions, to the cent, in every
-- month. A residual means a customer-month was counted in two regions or
-- dropped out of one, which is the failure a regional migration actually
-- produces and the one a per-region row count cannot see.
select distinct month, rollup_residual_usd_cents
from {{ ref('fct_region_reconciliation') }}
where rollup_residual_usd_cents <> 0

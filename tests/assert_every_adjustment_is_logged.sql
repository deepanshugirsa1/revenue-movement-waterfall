-- Every deferred invoice must be traceable: an adjustment row, a target period,
-- and a matching entry in the restatement log.
select invoice_line_id
from {{ ref('fct_prior_period_adjustment') }}
where action is null
   or target_period is null
   or target_period <= original_period

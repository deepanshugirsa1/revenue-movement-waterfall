-- Invoices that arrived after their period was closed. They are never written
-- back into the closed month; they are carried into the first open month with
-- a line in restatement_log pointing at where they came from.
select
    p.invoice_line_id,
    p.customer_id,
    p.original_period,
    p.target_period,
    p.line_amount_cents,
    p.reason,
    p.load_batch,
    l.logged_at,
    l.action
from {{ source('raw', 'prior_period_adjustments') }} p
left join {{ source('raw', 'restatement_log') }} l
       on l.invoice_line_id = p.invoice_line_id

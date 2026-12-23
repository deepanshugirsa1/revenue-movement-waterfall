-- Dedupe re-exported lines on invoice_line_id (latest export wins), then drop
-- voids and drafts. A draft is not a bill; a void was replaced by a reissue.
with ranked as (
    select
        *,
        row_number() over (
            partition by invoice_line_id order by exported_at desc
        ) as rn
    from {{ source('raw', 'raw_invoice_lines') }}
)
select
    invoice_line_id,
    invoice_id,
    customer_id,
    subscription_id,
    period_start,
    period_end,
    months_covered,
    line_amount_cents,
    line_type,
    invoice_status,
    issued_at,
    exported_at,
    region,
    billing_currency
from ranked
where rn = 1
  and invoice_status not in ('void', 'draft')

-- Recognize each invoice line straight-line across the months it covers.
-- Integer cents: the remainder is allocated to the first month so that the
-- recognized months always sum back to the invoiced amount exactly.
with exploded as (
    select
        l.invoice_line_id,
        l.customer_id,
        l.line_type,
        l.region,
        l.billing_currency,
        l.line_amount_cents,
        l.months_covered,
        l.period_start,
        cast(g.i as integer) as month_offset
    from {{ ref('stg_invoice_lines') }} l,
         lateral generate_series(0, l.months_covered - 1) g(i)
),
recognized as (
    select
        invoice_line_id,
        customer_id,
        line_type,
        region,
        billing_currency,
        cast(period_start + (month_offset * interval 1 month) as date) as month,
        case
            when month_offset = 0
                then (line_amount_cents // months_covered)
                     + (line_amount_cents % months_covered)
            else (line_amount_cents // months_covered)
        end as recognized_cents
    from exploded
)
-- Convert at the month's effective rate, with the same integer rule used on
-- the expected side, so a tie in local currency is still a tie in USD.
select
    r.invoice_line_id,
    r.customer_id,
    r.line_type,
    r.region,
    r.billing_currency,
    r.month,
    r.recognized_cents,
    (r.recognized_cents * f.rate_usd_ppm) // 1000000 as recognized_usd_cents,
    f.effective_version as fx_version
from recognized r
join {{ ref('int_fx_effective') }} f
  on f.rate_month = r.month
 and f.currency   = r.billing_currency

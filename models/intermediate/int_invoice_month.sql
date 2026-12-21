-- Recognize each invoice line straight-line across the months it covers.
-- Integer cents: the remainder is allocated to the first month so that the
-- recognized months always sum back to the invoiced amount exactly.
with exploded as (
    select
        l.invoice_line_id,
        l.customer_id,
        l.line_type,
        l.line_amount_cents,
        l.months_covered,
        l.period_start,
        cast(g.i as integer) as month_offset
    from {{ ref('stg_invoice_lines') }} l,
         lateral generate_series(0, l.months_covered - 1) g(i)
)
select
    invoice_line_id,
    customer_id,
    line_type,
    cast(period_start + (month_offset * interval 1 month) as date) as month,
    case
        when month_offset = 0
            then (line_amount_cents // months_covered)
                 + (line_amount_cents % months_covered)
        else (line_amount_cents // months_covered)
    end as recognized_cents
from exploded

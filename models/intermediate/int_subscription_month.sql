-- Expand each version across the months it covers: one row per customer-month.
select
    v.customer_id,
    s.month,
    v.subscription_id,
    v.plan_code,
    v.seats,
    v.term,
    v.region,
    v.billing_currency,
    v.mrr_cents,
    -- integer micro-unit conversion at the month's effective rate
    (v.mrr_cents * f.rate_usd_ppm) // 1000000 as mrr_usd_cents,
    f.effective_version as fx_version,
    f.is_frozen as fx_is_frozen
from {{ ref('stg_subscription_versions') }} v
join {{ ref('int_month_spine') }} s
  on s.month >= v.valid_from
 and s.month <  v.valid_to
join {{ ref('int_fx_effective') }} f
  on f.rate_month = s.month
 and f.currency   = v.billing_currency

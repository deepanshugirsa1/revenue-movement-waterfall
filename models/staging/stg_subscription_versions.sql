-- One row per subscription version (SCD Type 2), half-open [valid_from, valid_to).
select
    subscription_id,
    customer_id,
    version_no,
    valid_from,
    valid_to,
    plan_code,
    seats,
    unit_price_cents,
    mrr_cents,
    term,
    status,
    region,
    billing_currency,
    date_trunc('month', valid_from) as valid_from_month
from {{ source('raw', 'raw_subscription_versions') }}

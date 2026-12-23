-- Dated USD conversion rates in integer micro units (USD per one unit of the
-- billing currency, times 1e6). Integers, not floats: a float rate cannot tie
-- a converted total back to the cent, and this project's whole point is that
-- it does. One row per currency, month and published version.
select
    rate_month,
    currency,
    rate_version,
    rate_usd_ppm,
    published_at
from {{ source('raw', 'raw_fx_rates') }}

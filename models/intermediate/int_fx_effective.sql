-- The one rate each currency-month is reported at.
--
-- A closed month uses the version that was frozen when it closed, even if a
-- corrected rate has been published since. An open month uses the latest
-- version. Without this rule a late rate correction silently restates a
-- quarter Finance has already reported, and nobody asked for that change.
with closed as (
    select period_month, status, fx_rate_version_at_close
    from {{ source('raw', 'close_periods') }}
),
picked as (
    select
        r.rate_month,
        r.currency,
        max(r.rate_version) as effective_version
    from {{ ref('stg_fx_rates') }} r
    left join closed c on c.period_month = r.rate_month
    where r.rate_version <= case
            when c.status = 'closed' then coalesce(c.fx_rate_version_at_close, 1)
            else 2147483647
        end
    group by 1, 2
)
select
    p.rate_month,
    p.currency,
    p.effective_version,
    r.rate_usd_ppm,
    coalesce(c.status, 'open') = 'closed' as is_frozen,
    (select count(*) from {{ ref('stg_fx_rates') }} s
      where s.rate_month = p.rate_month and s.currency = p.currency
        and s.rate_version > p.effective_version) as later_versions_withheld
from picked p
join {{ ref('stg_fx_rates') }} r
  on r.rate_month = p.rate_month
 and r.currency = p.currency
 and r.rate_version = p.effective_version
left join closed c on c.period_month = p.rate_month

-- Per region and month: what each region's own ledger says, and what the
-- global roll-up says. Regions are reconciled independently because the data
-- is processed and stored in region, then rolled up once. The roll-up is the
-- sum of the regions and nothing else, so a line counted in two regions or a
-- region missing from the roll-up shows here as a non-zero residual.
with by_region as (
    select
        region,
        month,
        billing_currency,
        count(distinct customer_id)       as customers,
        sum(expected_cents)               as expected_local_cents,
        sum(recognized_cents)             as recognized_local_cents,
        sum(expected_usd_cents)           as expected_usd_cents,
        sum(recognized_usd_cents)         as recognized_usd_cents,
        sum(case when variance_reason = 'unexplained' then 1 else 0 end)
                                          as unexplained_customer_months
    from {{ ref('fct_revenue_reconciliation') }}
    group by 1, 2, 3
),
global as (
    select month, sum(recognized_usd_cents) as global_recognized_usd_cents
    from {{ ref('fct_revenue_reconciliation') }}
    group by 1
),
quarantined as (
    select offered_region as region, count(*) as cross_region_quarantined
    from {{ source('raw', 'quarantine_cross_region') }}
    group by 1
)
select
    b.region,
    b.month,
    b.billing_currency,
    b.customers,
    b.expected_local_cents,
    b.recognized_local_cents,
    b.recognized_local_cents - b.expected_local_cents as variance_local_cents,
    b.expected_usd_cents,
    b.recognized_usd_cents,
    b.recognized_usd_cents - b.expected_usd_cents     as variance_usd_cents,
    b.unexplained_customer_months,
    g.global_recognized_usd_cents,
    sum(b.recognized_usd_cents) over (partition by b.month)
        as regions_summed_usd_cents,
    sum(b.recognized_usd_cents) over (partition by b.month)
        - g.global_recognized_usd_cents                as rollup_residual_usd_cents,
    coalesce(q.cross_region_quarantined, 0)            as cross_region_quarantined
from by_region b
join global g on g.month = b.month
left join quarantined q on q.region = b.region

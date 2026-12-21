-- Grain guard: overlapping SCD Type 2 versions would silently inflate ARR.
select customer_id, month, count(*) as rows_at_grain
from {{ ref('int_subscription_month') }}
group by 1, 2
having count(*) > 1

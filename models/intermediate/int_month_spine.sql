select cast(m as date) as month
from generate_series(date '2024-01-01', date '2026-12-01', interval 1 month) t(m)

-- Nothing may land in a closed period after it was closed. Late invoices are
-- carried to the first open month as a prior-period adjustment instead.
select l.invoice_line_id, l.period_start, c.closed_at, l.exported_at
from {{ source('raw', 'raw_invoice_lines') }} l
join {{ source('raw', 'close_periods') }} c
  on c.period_month = date_trunc('month', l.period_start)
where c.status = 'closed'
  and l.exported_at > cast(c.closed_at as date)

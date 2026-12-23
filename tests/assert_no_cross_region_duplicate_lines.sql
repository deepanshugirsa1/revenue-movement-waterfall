-- An invoice line lives in exactly one region. If the same line id was
-- accepted under two regions, residency is broken and every global total
-- double counts it.
select invoice_line_id, count(distinct region) as regions
from {{ source('raw', 'raw_invoice_lines') }}
group by 1
having count(distinct region) > 1

{{ config(severity='warn') }}

select r.order_id, r._source_row_num
from {{ ref('raw_shopify_orders') }} r
join {{ ref('stg_shopify_orders') }} o using (order_id, _source_row_num)
where {% for field in ['financial_status','created_at_raw','subtotal','shipping','taxes','total'] %}
    nullif(trim(r.{{ field }}), '') is null {{ 'or' if not loop.last }}
{% endfor %}

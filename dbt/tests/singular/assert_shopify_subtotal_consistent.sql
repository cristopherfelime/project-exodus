select order_id from {{ ref('raw_shopify_orders') }}
group by order_id having count(distinct {{ parse_money('subtotal') }}) > 1

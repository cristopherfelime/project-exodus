select report_month, sku, max(product_title) as product_title, sum(lineitem_quantity) as units_sold,
    sum(line_item_gross) as line_item_gross, sum(allocated_discount) as allocated_discount,
    sum(line_item_net) as line_item_net, sum(allocated_refund) as allocated_refund,
    {{ safe_divide('sum(allocated_refund)','sum(line_item_net)') }} as sku_refund_rate_cohort,
    count(distinct order_id) filter (where discount_amount > 0) as discounted_orders,
    count(distinct order_id) filter (where discount_amount = 0) as full_price_orders
from {{ ref('stg_shopify_order_items') }}
where is_valid_order
group by report_month, sku

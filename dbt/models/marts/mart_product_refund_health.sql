select report_month, sku, product_title, units_sold, line_item_gross, allocated_discount,
    line_item_net, allocated_refund, sku_refund_rate_cohort as refund_rate_cohort,
    discounted_orders, full_price_orders,
    {{ safe_divide('line_item_net','sum(line_item_net) over (partition by report_month)') }} as revenue_share,
    {{ safe_divide('allocated_refund','sum(allocated_refund) over (partition by report_month)') }} as refund_dollar_share
from {{ ref('int_product_performance') }}

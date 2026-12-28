with orders as (
    select order_date as date, sum(gross_sales) as gross_sales, sum(discount_amount) as discounts,
        sum(subtotal) as subtotal, sum(refunded_amount) as refunded_amount, sum(net_sales) as net_sales,
        count(*) as valid_orders, count(distinct customer_key) as unique_customers,
        count(*) filter (where is_first_valid_order) as new_customers
    from {{ ref('stg_shopify_orders') }} where is_valid_order group by order_date
), ads as (
    select date, sum(spend) as total_ad_spend,
        sum(spend) filter (where channel = 'meta') as meta_spend,
        sum(spend) filter (where channel = 'google') as google_spend,
        sum(platform_revenue) filter (where channel = 'meta') as meta_platform_revenue,
        sum(platform_revenue) filter (where channel = 'google') as google_platform_revenue
    from {{ ref('int_daily_channel_spend') }} group by date
), daily as (
    select date, {{ report_month('date') }} as report_month,
        {% for metric in ['gross_sales','discounts','subtotal','refunded_amount','net_sales','valid_orders',
                          'unique_customers','new_customers','total_ad_spend','meta_spend','google_spend',
                          'meta_platform_revenue','google_platform_revenue'] %}
        coalesce({{ metric }}, 0) as {{ metric }}{{ ',' if not loop.last }}
        {% endfor %}
    from orders full outer join ads using (date)
)
select *, {{ safe_divide('net_sales','total_ad_spend') }} as blended_mer,
    {{ safe_divide('subtotal','valid_orders') }} as aov,
    {{ safe_divide('net_sales','valid_orders') }} as net_aov,
    {{ safe_divide('refunded_amount','subtotal') }} as refund_rate_cohort
from daily

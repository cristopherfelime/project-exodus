{% set additive = ['valid_orders','gross_sales','subtotal','refunded_amount','net_sales','total_ad_spend',
                   'meta_spend','google_spend','meta_platform_revenue','google_platform_revenue','new_customers'] %}
{% set metrics = additive + ['discount_amount','discount_rate','blended_mer','overlap_ratio','aov','net_aov',
                             'discounted_aov','full_price_aov','unique_customers','blended_cac','blended_ncac',
                             'refund_rate_cohort','refunded_order_rate'] %}
with monthly as (
    select report_month, sum(discounts) as discount_amount
        {% for metric in additive %}
        , sum({{ metric }}) as {{ metric }}
        {% endfor %}
    from {{ ref('int_daily_blended_metrics') }} group by report_month
), customers as (
    select report_month, count(distinct customer_key) as customers,
        avg(subtotal) filter (where discount_amount > 0) as discounted_aov,
        avg(subtotal) filter (where discount_amount = 0) as full_price_aov,
        {{ safe_divide('count(*) filter (where refunded_amount > 0)','count(*)') }} as refunded_order_rate
    from {{ ref('stg_shopify_orders') }} where is_valid_order group by report_month
), kpis as (
    select m.*, coalesce(customers, 0) as unique_customers, discounted_aov, full_price_aov, refunded_order_rate,
        {{ safe_divide('discount_amount','gross_sales') }} as discount_rate,
        {{ safe_divide('net_sales','total_ad_spend') }} as blended_mer,
        {{ safe_divide('meta_platform_revenue + google_platform_revenue','net_sales') }} as overlap_ratio,
        {{ safe_divide('subtotal','valid_orders') }} as aov,
        {{ safe_divide('net_sales','valid_orders') }} as net_aov,
        {{ safe_divide('total_ad_spend','customers') }} as blended_cac,
        {{ safe_divide('total_ad_spend','new_customers') }} as blended_ncac,
        {{ safe_divide('refunded_amount','subtotal') }} as refund_rate_cohort
    from monthly m left join customers using (report_month)
), prior as (
    select *
        {% for metric in metrics %}
        , lag({{ metric }}) over (order by report_month) as prev_{{ metric }}
        {% endfor %}
    from kpis
)
select *
    {% for metric in metrics %}
    , {{ safe_divide(metric ~ ' - prev_' ~ metric, 'prev_' ~ metric) }} as mom_{{ metric }}_delta_pct
    {% endfor %}
from prior

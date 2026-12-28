with filled as (
    select order_id, _source_row_num,
        row_number() over order_rows as seq,
        {% for field in ['order_name','customer_key','financial_status','created_at_raw','order_currency',
                         'subtotal','shipping','taxes','total','discount_code','discount_amount',
                         'refunded_amount','landing_site_raw','cancelled_at_raw'] %}
        {{ first_nonblank(field) }} as {{ field }}{{ ',' if not loop.last }}
        {% endfor %}
    from {{ ref('raw_shopify_orders') }}
    window order_rows as (
        partition by order_id order by _source_row_num
        rows between unbounded preceding and unbounded following
    )
), typed as (
    select order_id, order_name, _source_row_num, customer_key, lower(financial_status) as financial_status,
        {{ to_reporting_tz('created_at_raw', var('exodus_reporting_tz')) }} as order_ts_local,
        {{ offset_timestamp('cancelled_at_raw') }} as cancelled_at,
        order_currency, upper(discount_code) as discount_code,
        {% for field in ['subtotal','shipping','taxes','total'] %}
        {{ parse_money(field) }} as {{ field }},
        {% endfor %}
        {{ parse_money("coalesce(discount_amount, '0')") }} as discount_amount,
        {{ parse_money("coalesce(refunded_amount, '0')") }} as refunded_amount,
        landing_site_raw,
        {{ parse_utm('landing_site_raw', 'utm_source') }} as utm_source_norm,
        {{ parse_utm('landing_site_raw', 'utm_medium') }} as utm_medium_norm,
        {{ parse_utm('landing_site_raw', 'utm_campaign') }} as utm_campaign_norm
    from filled where seq = 1
), orders as (
    select *, cast(order_ts_local as date) as order_date,
        {{ report_month('order_ts_local') }} as report_month,
        coalesce(financial_status in ('paid','partially_paid','partially_refunded','refunded'), false) as is_valid_order,
        subtotal + discount_amount as gross_sales, subtotal - refunded_amount as net_sales,
        coalesce(utm_source_norm, utm_medium_norm, utm_campaign_norm) is not null as has_utm
    from typed
)
select *, is_valid_order and customer_key is not null and
    row_number() over (partition by customer_key, is_valid_order order by order_ts_local, order_id) = 1
    as is_first_valid_order
from orders

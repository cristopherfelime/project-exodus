-- Join the single forward-filled header back to its lines before allocation.
with lines as (
    select r.order_id, r._source_row_num, o.order_name, o.customer_key, o.financial_status,
        o.order_ts_local, o.order_date, o.report_month, o.is_valid_order, o.order_currency,
        o.subtotal, o.shipping, o.taxes, o.total, o.discount_code, o.discount_amount,
        o.refunded_amount, o.landing_site_raw, o.cancelled_at,
        row_number() over (partition by r.order_id order by r._source_row_num) as line_item_seq,
        count(*) over (partition by r.order_id) as line_count,
        coalesce(nullif(upper(trim(r.lineitem_sku)), ''), 'UNKNOWN-SKU') as sku,
        trim(r.lineitem_name) as product_title,
        {{ parse_int('r.lineitem_quantity') }} as lineitem_quantity,
        {{ parse_money('r.lineitem_price') }} as lineitem_price,
        {{ parse_money("coalesce(nullif(trim(r.lineitem_discount), ''), '0')") }} as lineitem_discount
    from {{ ref('raw_shopify_orders') }} r
    left join {{ ref('stg_shopify_orders') }} o on r.order_id = o.order_id
), gross as (
    select *, lineitem_quantity * lineitem_price as line_item_gross,
        discount_amount - sum(lineitem_discount) over (partition by order_id) as residual
    from lines
), weights as (
    select *, case when sum(line_item_gross - lineitem_discount) over (partition by order_id) = 0
                   then lineitem_quantity else line_item_gross - lineitem_discount end as weight
    from gross
), discounts as (
    select *, {{ prorate('residual', 'weight') }} as discount_part
    from weights
), allocated as (
    select *, lineitem_discount + {{ settle_last('residual','discount_part') }} as allocated_discount
    from discounts
), net as (
    select *, line_item_gross - allocated_discount as line_item_net
    from allocated
), refund_weights as (
    select *, case when sum(line_item_net) over (partition by order_id) = 0
                   then weight else line_item_net end as refund_weight
    from net
), refunds as (
    select *, {{ prorate('refunded_amount','refund_weight') }} as refund_part
    from refund_weights
)
select order_id, _source_row_num, line_item_seq, order_name, customer_key, financial_status,
    order_ts_local, order_date, report_month, is_valid_order, order_currency, subtotal, shipping,
    taxes, total, discount_code, discount_amount, refunded_amount, landing_site_raw, cancelled_at,
    sku, product_title, lineitem_quantity, lineitem_price, lineitem_discount,
    line_item_gross, allocated_discount, line_item_net,
    {{ settle_last('refunded_amount','refund_part') }} as allocated_refund
from refunds

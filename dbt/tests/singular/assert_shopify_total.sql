{{ config(severity='warn') }}

select order_id, total, subtotal, shipping, taxes from {{ ref('stg_shopify_orders') }}
where abs(total - subtotal - shipping - taxes) > 0.01

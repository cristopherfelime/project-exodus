{{ config(severity='warn') }}

select order_id, line_item_seq from {{ ref('stg_shopify_order_items') }} where sku = 'UNKNOWN-SKU'

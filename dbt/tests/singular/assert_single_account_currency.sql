{{ config(severity='error') }}

{% for model, field in [('stg_meta_ads','account_currency'),('stg_google_ads','currency_code'),('stg_shopify_orders','order_currency')] %}
select distinct '{{ model }}' as source_name, {{ field }} as currency from {{ ref(model) }}
where {{ field }} <> '{{ var("exodus_brand_currency") }}'
{% if not loop.last %}union all{% endif %}
{% endfor %}

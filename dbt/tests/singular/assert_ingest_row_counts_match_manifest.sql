{{ config(severity='error') }}

with manifest as (select sources from {{ client_manifest() }}),
counts as (
    {% for source in ['shopify_orders','meta_ads','google_ads','campaign_utm_map'] %}
    select '{{ source }}' as source_name, sources.{{ source }}.rows_emitted as expected,
        (select count(*) from {{ ref('raw_' ~ source) }}) as actual
    from manifest
    {% if not loop.last %}union all{% endif %}
    {% endfor %}
)
select * from counts where actual is distinct from expected

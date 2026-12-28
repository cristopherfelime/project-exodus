{{ config(severity='error') }}

{% for source in ['stg_meta_ads','stg_google_ads'] %}
select channel, date, campaign_id, campaign_name from {{ ref(source) }}
where campaign_id is null or not {{ numeric_id('campaign_id') }}
    or {{ summary_name('campaign_name') }}
{% if not loop.last %}union all{% endif %}
{% endfor %}

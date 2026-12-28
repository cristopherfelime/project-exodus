{% for source in ['stg_meta_ads','stg_google_ads'] %}
select channel, date, {{ report_month('date') }} as report_month, campaign_id, campaign_name,
    spend, impressions, clicks, conversions, platform_revenue
from {{ ref(source) }}
{% if not loop.last %}union all{% endif %}
{% endfor %}

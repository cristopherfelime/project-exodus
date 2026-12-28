select 'meta' as channel, cast(reporting_starts as date) as date,
    cast(reporting_ends as date) as reporting_ends,
    trim(campaign_id) as campaign_id, trim(campaign_name) as campaign_name,
    attribution_setting, trim(account_currency) as account_currency,
    {{ parse_money('amount_spent_raw') }} as spend,
    {{ parse_int('impressions') }} as impressions,
    {{ parse_int('reach') }} as reach,
    {{ parse_int('link_clicks') }} as clicks,
    {{ parse_decimal('purchases') }} as conversions,
    {{ parse_money('purchase_conversion_value') }} as platform_revenue,
    {% for field in ['amount_spent_raw','impressions','reach','link_clicks','purchases','purchase_conversion_value'] %}
    case when {{ clean_sentinel(field) }} is null then 1 else 0 end {{ '+' if not loop.last }}
    {% endfor %} as sentinel_cell_count
from {{ ref('raw_meta_ads') }}

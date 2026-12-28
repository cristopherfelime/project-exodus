with campaigns as (
    select {{ report_month('date') }} as report_month, campaign_id, max(campaign_name) as campaign_name,
        max(campaign_type) as campaign_type, max(segment) as segment,
        {{ ad_totals() }}
    from {{ ref('stg_google_ads') }}
    group by {{ report_month('date') }}, campaign_id
)
select *, {{ ad_ratios() }}
from campaigns

with campaigns as (
    select {{ report_month('date') }} as report_month, campaign_id, max(campaign_name) as campaign_name,
        {{ ad_totals() }}
    from {{ ref('stg_meta_ads') }}
    group by {{ report_month('date') }}, campaign_id
)
select *, {{ ad_ratios() }},
    row_number() over (partition by report_month order by spend desc, campaign_id) as spend_rank
from campaigns

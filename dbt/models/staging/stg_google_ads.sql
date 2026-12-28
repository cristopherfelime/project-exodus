with overrides as (
    -- Several UTM aliases can point to one platform campaign.
    select trim(platform_campaign_id) as campaign_id, max(nullif(trim(segment), '')) as segment
    from {{ ref('raw_campaign_utm_map') }} where channel = 'google'
    group by trim(platform_campaign_id)
)
select 'google' as channel, {{ google_date('g.day') }} as date,
    trim(g.campaign_id) as campaign_id, trim(g.campaign_name) as campaign_name,
    trim(g.campaign_type) as campaign_type, nullif(trim(g.currency_code), '') as currency_code,
    {{ parse_money('g.cost') }} as spend,
    {{ parse_int('g.impressions') }} as impressions,
    {{ parse_int('g.clicks') }} as clicks,
    {{ parse_decimal('g.conversions') }} as conversions,
    {{ parse_money('g.conv_value') }} as platform_revenue,
    case when m.segment is not null then m.segment
         when trim(g.campaign_type) = 'Performance Max' then 'PMax'
         when trim(g.campaign_type) = 'Shopping' then 'Shopping'
         when trim(g.campaign_type) = 'Search' then
             case when false
             {% for term in var('exodus_brand_terms') %}
                 or position({{ normalize_token("'" ~ term | replace("'", "''") ~ "'") }}
                             in {{ normalize_token('g.campaign_name') }}) > 0
             {% endfor %}
             then 'Brand' else 'Non-Brand' end
         else 'Other' end as segment
from {{ ref('raw_google_ads') }} g
left join overrides m on trim(g.campaign_id) = m.campaign_id

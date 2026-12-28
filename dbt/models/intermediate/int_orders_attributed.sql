with mapping as (
    select {{ canonical_utm('utm_source_norm','utm_source') }} as source_key,
        {{ canonical_utm('utm_campaign_norm','utm_campaign') }} as campaign_key,
        channel, trim(platform_campaign_id) as platform_campaign_id
    from {{ ref('raw_campaign_utm_map') }}
)
select o.*,
    case when m.channel is not null then m.channel
         when o.utm_source_norm in ('meta','google') then o.utm_source_norm
         when o.has_utm then 'other_utm' else 'direct_or_organic' end as attributed_channel,
    case when m.channel is not null then m.platform_campaign_id
         when o.has_utm then 'unmapped' end as platform_campaign_id,
    case when m.channel is not null then 'matched'
         when o.utm_source_norm in ('meta','google') then 'unmapped'
         when o.has_utm then 'other_utm' else 'direct_or_organic' end as attribution_status
from {{ ref('stg_shopify_orders') }} o
left join mapping m on o.utm_source_norm = m.source_key and o.utm_campaign_norm = m.campaign_key
where o.is_valid_order

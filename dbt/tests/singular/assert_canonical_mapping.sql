with mapping as (
    select channel, {{ canonical_utm('utm_source_norm','utm_source') }} as source_key,
        {{ canonical_utm('utm_campaign_norm','utm_campaign') }} as campaign_key,
        {{ canonical_utm('utm_medium_norm','utm_medium') }} as medium_key
    from {{ ref('raw_campaign_utm_map') }}
)
select source_key, campaign_key from mapping
group by source_key, campaign_key
having count(*) > 1 or campaign_key is null or source_key is null
    or min(channel) <> source_key or min(medium_key) not in ('paid_social','cpc') or min(medium_key) is null

{{ config(severity='warn') }}

select distinct m.channel, m.platform_campaign_id from {{ ref('raw_campaign_utm_map') }} m
where not exists (
    select 1 from {{ ref('int_daily_channel_spend') }} a
    where a.channel = m.channel and a.campaign_id = trim(m.platform_campaign_id)
)

with channels as (
    select 'meta' as channel union all select 'google'
), totals as (
    select report_month, channel, {{ ad_totals() }}
    from {{ ref('int_daily_channel_spend') }} group by report_month, channel
), matrix as (
    select m.report_month, c.channel, m.total_ad_spend, m.overlap_ratio,
        {% for field in ['spend','platform_revenue','impressions','clicks','conversions'] %}
        coalesce(t.{{ field }}, 0) as {{ field }}{{ ',' if not loop.last }}
        {% endfor %}
    from {{ ref('mart_monthly_kpis') }} m cross join channels c
    left join totals t on m.report_month = t.report_month and c.channel = t.channel
)
select *, {{ ad_ratios() }},
    {{ safe_divide('spend','total_ad_spend') }} as spend_share,
    {{ var('exodus_break_even_roas') }} as break_even_roas
from matrix

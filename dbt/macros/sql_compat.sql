{# dbt normally prefixes custom schemas with the target schema. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ 'dq_failures' if custom_schema_name == 'dq_failures' else target.schema }}
{%- endmacro %}

{% macro safe_divide(n, d) -%}
    (cast(({{ n }}) as double) / nullif(({{ d }}), 0))
{%- endmacro %}

{% macro clean_sentinel(expr) -%}
    nullif(nullif(nullif(trim({{ expr }}), ''), '--'), '-')
{%- endmacro %}

{% macro parse_money(expr) -%}
    try_cast(regexp_replace({{ clean_sentinel(expr) }}, 'US[D$]|[$,\s]', '', 'g') as decimal(18,2))
{%- endmacro %}

{% macro parse_pct(expr) -%}
    {{ safe_divide("try_cast(regexp_replace(" ~ clean_sentinel(expr) ~ ", '[%[:space:]]', '', 'g') as double)", "100.0") }}
{%- endmacro %}

{% macro parse_int(expr) -%}
    try_cast(regexp_replace({{ clean_sentinel(expr) }}, '[,\s]', '', 'g') as bigint)
{%- endmacro %}

{% macro parse_decimal(expr) -%}
    try_cast(regexp_replace({{ clean_sentinel(expr) }}, '[,\s]', '', 'g') as decimal(18,2))
{%- endmacro %}

{% macro offset_timestamp(expr) -%}
    try_cast(regexp_replace(trim({{ expr }}), '\s+([+-][0-9]{2}:?[0-9]{2})$', '\1') as timestamptz)
{%- endmacro %}

{% macro to_reporting_tz(expr, tz) -%}
    timezone('{{ tz }}', {{ offset_timestamp(expr) }})
{%- endmacro %}

{% macro report_month(expr) -%}
    strftime({{ expr }}, '%Y-%m')
{%- endmacro %}

{% macro google_date(expr) -%}
    cast(try_strptime(trim({{ expr }}), ['%Y-%m-%d', '%b %d, %Y']) as date)
{%- endmacro %}

{% macro url_decode_compat(expr) -%}
    {% set once = "url_decode(replace(" ~ expr ~ ", '+', ' '))" %}
    case when regexp_matches({{ once }}, '%(2[0-9a-fA-F]|7[cC]|3[dD]|5[fF])')
         then url_decode({{ once }}) else {{ once }} end
{%- endmacro %}

{% macro normalize_token(expr) -%}
    nullif(trim(both '_' from regexp_replace(lower(trim({{ expr }})), '[^a-z0-9]+', '_', 'g')), '')
{%- endmacro %}

{% macro canonical_utm(expr, key) -%}
    {% set token = normalize_token(url_decode_compat(expr)) %}
    {% if key == 'utm_source' %}
        case when {{ token }} in ('facebook','fb','ig','instagram','meta') then 'meta'
             when {{ token }} in ('google','adwords','gads','youtube') then 'google'
             else {{ token }} end
    {% elif key == 'utm_medium' %}
        case when {{ token }} in ('cpc','ppc','paid_search','paidsearch','sem') then 'cpc'
             when {{ token }} in ('paid_social','paidsocial','social_paid','cpm') then 'paid_social'
             else {{ token }} end
    {% else %}
        {{ token }}
    {% endif %}
{%- endmacro %}

{% macro parse_utm(landing_site_raw, key) -%}
    {% set query = "regexp_extract(" ~ landing_site_raw ~ ", '^[^?#]*[?]([^#]*)', 1)" %}
    {% set value = "regexp_extract(" ~ query ~ ", '(?i)(?:^|&)[[:space:]]*" ~ key ~ "[[:space:]]*=([^&]*)', 1)" %}
    {{ canonical_utm(value, key) }}
{%- endmacro %}

{% macro numeric_id(expr) -%}
    regexp_full_match({{ expr }}, '[0-9]+')
{%- endmacro %}

{% macro summary_name(expr) -%}
    regexp_matches({{ expr }}, '(?i)^(Total|Results from)\b')
{%- endmacro %}

{% macro first_nonblank(expr) -%}
    first_value(nullif(trim({{ expr }}), '') ignore nulls) over order_rows
{%- endmacro %}

{% macro prior_days(days) -%}
    order by date range between interval '{{ days }}' day preceding and interval '1' day preceding
{%- endmacro %}

{% macro trailing_median(expr, window) -%}
    median({{ expr }}) over {{ window }}
{%- endmacro %}

{% macro month_dates(month) -%}
    generate_series(date '{{ month }}-01', date '{{ month }}-01' + interval '1 month' - interval '1 day', interval '1 day')
{%- endmacro %}

{% macro prorate(amount, weight) -%}
    cast(round({{ safe_divide(amount ~ ' * ' ~ weight, 'sum(' ~ weight ~ ') over (partition by order_id)') }}, 2) as decimal(18,2))
{%- endmacro %}

{% macro settle_last(amount, part) -%}
    case when line_item_seq = line_count then {{ amount }} -
        sum(case when line_item_seq < line_count then {{ part }} else 0 end) over (partition by order_id)
        else {{ part }} end
{%- endmacro %}

{% macro ad_totals() %}
    sum(spend) as spend, sum(coalesce(platform_revenue, 0)) as platform_revenue,
    sum(coalesce(impressions, 0)) as impressions, sum(coalesce(clicks, 0)) as clicks,
    sum(coalesce(conversions, 0)) as conversions
{% endmacro %}

{% macro ad_ratios() %}
    {{ safe_divide('platform_revenue','spend') }} as platform_roas,
    {{ safe_divide('clicks','impressions') }} as ctr,
    {{ safe_divide('spend','clicks') }} as cpc,
    {{ safe_divide('spend','conversions') }} as cpa
{% endmacro %}

{% macro spend_history() %}
    with daily as (
        select report_month, channel, date, sum(spend) as spend, min(spend) as minimum_spend
        from {{ ref('int_daily_channel_spend') }} group by report_month, channel, date
    )
    select *,
        lag(date) over chronological as prior_date,
        lag(spend) over chronological as prior_spend,
        {{ trailing_median('spend','baseline') }} as typical,
        avg(spend) over baseline as mean_spend, stddev_samp(spend) over baseline as deviation
    from daily
    window chronological as (partition by channel order by date),
        baseline as (partition by channel {{ prior_days(var('dq_spend_zscore_window_days')) }})
{% endmacro %}

{% macro dq_observations(id) %}
    {% if id == 8 %}
        with items as (
            select report_month, sum(line_item_net) as li_net
            from {{ ref('stg_shopify_order_items') }} where is_valid_order group by report_month
        ), orders as (
            select report_month, sum(subtotal) as order_subtotal
            from {{ ref('stg_shopify_orders') }} where is_valid_order group by report_month
        )
        select report_month, li_net, order_subtotal,
            abs(coalesce(li_net, 0) - coalesce(order_subtotal, 0)) as drift,
            abs(coalesce(order_subtotal, 0)) as base
        from items full outer join orders using (report_month)
    {% elif id == 9 %}
        select report_month, order_id, refunded_amount, total from {{ ref('stg_shopify_orders') }}
    {% elif id in [10,11] %}
        select distinct report_month, overlap_ratio from {{ ref('mart_channel_matrix') }}
    {% elif id in [12,13,14] %}
        {{ spend_history() }}
    {% elif id == 15 %}
        select report_month, blended_mer from {{ ref('mart_monthly_kpis') }}
    {% elif id == 16 %}
        select report_month, date, aov, {{ trailing_median('aov','baseline') }} as typical
        from {{ ref('int_daily_blended_metrics') }}
        window baseline as ({{ prior_days(var('dq_aov_baseline_days')) }})
    {% elif id == 17 %}
        select report_month, date, refund_rate_cohort from {{ ref('int_daily_blended_metrics') }}
        union all
        select report_month, cast(null as date), refund_rate_cohort from {{ ref('mart_monthly_kpis') }}
    {% elif id == 19 %}
        select distinct a.report_month, a.channel, a.campaign_id, m.platform_campaign_id
        from {{ ref('int_daily_channel_spend') }} a
        left join {{ ref('raw_campaign_utm_map') }} m
            on a.channel = m.channel and a.campaign_id = trim(m.platform_campaign_id)
    {% elif id == 20 %}
        with expected as (
            select cast(d as date) as date, channel
            from {{ month_dates(var('exodus_report_month')) }} as calendar(d)
            cross join (select 'google' as channel union all select 'meta') channels
        )
        select distinct '{{ var("exodus_report_month") }}' as report_month, e.date, e.channel,
            a.date is null or b.date is null as missing
        from expected e
        left join {{ ref('int_daily_channel_spend') }} a on e.date = a.date and e.channel = a.channel
        left join {{ ref('int_daily_blended_metrics') }} b on e.date = b.date
    {% elif id == 21 %}
        select report_month,
            {{ safe_divide("sum(case when platform_campaign_id = 'unmapped' then net_sales else 0 end)", 'sum(net_sales)') }} as unmapped_revenue_share
        from {{ ref('int_orders_attributed') }} group by report_month
    {% endif %}
{% endmacro %}

{# Each gate uses the same row-level observations in the test and the monthly scorecard. #}
{% macro dq_rows(id) %}
    {% set rules = {
        8: (safe_divide('drift','base'), 'dq_line_item_recon_tolerance_pct'),
        9: ('refunded_amount - total', none),
        10: ('overlap_ratio','dq_overlap_ratio_error_max','dq_overlap_ratio_error_min'),
        11: ('overlap_ratio','dq_overlap_ratio_warn','dq_overlap_ratio_warn_min'),
        12: (safe_divide('spend','typical'),'dq_spend_spike_error_multiple'),
        13: ("case when date = prior_date + interval '1 day' then abs(" ~ safe_divide('spend - prior_spend','prior_spend') ~ ") end",'dq_spend_dod_swing_pct'),
        14: ('abs(' ~ safe_divide('spend - mean_spend','deviation') ~ ')','dq_spend_zscore_warn'),
        15: ('blended_mer','dq_mer_warn_max','dq_mer_warn_min'),
        16: ('abs(' ~ safe_divide('aov - typical','typical') ~ ')','dq_aov_deviation_pct'),
        17: ('refund_rate_cohort','dq_refund_rate_warn'),
        19: ('case when platform_campaign_id is null then 1 else 0 end', none),
        20: ('case when missing then 1 else 0 end', none),
        21: ('unmapped_revenue_share','dq_unmapped_share_warn')
    } %}
    {% set rule = rules[id] %}
    with observations as ({{ dq_observations(id) }}),
    measured as (
        select *, cast({{ rule[0] }} as double) as observed_value,
            {{ var(rule[1]) if rule[1] else 0 }} as upper_limit
        from observations
    )
    select *,
        {% if rule | length == 3 %}
        case when observed_value < {{ var(rule[2]) }} then {{ var(rule[2]) }} else upper_limit end as threshold_value,
        observed_value < {{ var(rule[2]) }} or observed_value > upper_limit
        {% else %}
        upper_limit as threshold_value,
        {% if id == 8 %}
        drift > upper_limit * base
        {% elif id == 12 %}
        minimum_spend < 0 or (typical > 0 and spend >= upper_limit * typical)
        {% else %}
        observed_value > upper_limit
        {% endif %}
        {% endif %} as failed
    from measured
{% endmacro %}

{# Compatibility entry points for callers using the project-prefixed API. #}
{% macro exodus_safe_divide(n, d) -%}
    {{ safe_divide(n, d) }}
{%- endmacro %}

{% macro exodus_try_cast(expr, type) -%}
    try_cast({{ expr }} as {{ type }})
{%- endmacro %}

{% macro exodus_url_decode(expr) -%}
    {{ url_decode_compat(expr) }}
{%- endmacro %}

{% macro exodus_regexp_extract(expr, pattern, group) -%}
    regexp_extract({{ expr }}, '{{ pattern | replace("'", "''") }}', {{ group }})
{%- endmacro %}

{% macro exodus_month_start(ts) -%}
    cast(date_trunc('month', {{ ts }}) as date)
{%- endmacro %}

{% macro exodus_to_reporting_tz(ts) -%}
    {{ to_reporting_tz(ts, var('exodus_reporting_tz')) }}
{%- endmacro %}

{% macro exodus_sha256(expr) -%}
    sha256({{ expr }})
{%- endmacro %}

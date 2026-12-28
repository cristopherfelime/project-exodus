{% set gates = [
    (8, 'assert_line_item_reconciliation', 'reconciliation', 'error', 'Monthly line net versus order subtotal'),
    (9, 'assert_refund_not_exceeding_total', 'reconciliation', 'error', 'Refund dollars above order total'),
    (10, 'assert_overlap_ratio_bounds', 'attribution', 'error', 'Impossible monthly overlap ratio'),
    (11, 'assert_overlap_ratio_warn', 'attribution', 'warn', 'Unusual monthly overlap ratio'),
    (12, 'assert_daily_spend_non_negative_and_no_spike', 'anomaly', 'error', 'Negative spend or spike versus trailing median'),
    (13, 'assert_daily_spend_dod_swing', 'anomaly', 'warn', 'Absolute daily channel spend change'),
    (14, 'assert_daily_spend_zscore', 'anomaly', 'warn', 'Absolute trailing channel spend z-score'),
    (15, 'assert_mer_in_range', 'anomaly', 'warn', 'Monthly blended MER'),
    (16, 'assert_aov_vs_trailing_median', 'anomaly', 'warn', 'Absolute daily AOV deviation from trailing median'),
    (17, 'assert_refund_rate_warn', 'anomaly', 'warn', 'Daily and monthly cohort refund rate'),
    (19, 'assert_utm_map_coverage', 'attribution', 'warn', 'Campaigns missing from the UTM map'),
    (20, 'assert_reporting_month_coverage', 'coverage', 'warn', 'Missing channel days in the report month'),
    (21, 'assert_unmapped_revenue_share', 'attribution', 'warn', 'Unmapped share of net sales')
] %}

with months as (
    select report_month from {{ ref('mart_monthly_kpis') }}
    union select report_month from {{ ref('stg_shopify_orders') }}
    union select '{{ var("exodus_report_month") }}'
), exclusions as (
    select report_month,
        count(*) filter (where financial_status = 'voided') as voided_orders,
        count(*) filter (where financial_status = 'pending') as pending_orders,
        count(*) filter (where is_valid_order and customer_key is null) as null_customer_key_orders
    from {{ ref('stg_shopify_orders') }} group by report_month
), direct as (
    select report_month,
        {{ safe_divide("sum(case when attributed_channel = 'direct_or_organic' then net_sales else 0 end)", 'sum(net_sales)') }} as direct_or_organic_share
    from {{ ref('int_orders_attributed') }} group by report_month
), sentinels as (
    select {{ report_month('date') }} as report_month, sum(sentinel_cell_count) as meta_sentinel_cells
    from {{ ref('stg_meta_ads') }} group by {{ report_month('date') }}
), diagnostics as (
    select * from months left join exclusions using (report_month)
    left join direct using (report_month) left join sentinels using (report_month)
)
{% for id, name, category, severity, description in gates %}
select report_month, '{{ name }}' as check_id, '{{ category }}' as category,
    '{{ severity }}' as severity_configured,
    case when count(*) filter (where failed) > 0 then '{{ severity }}'
         when count(observed_value) = 0 then 'skipped' else 'pass' end as status,
    {% if id in [19,20] %}sum(observed_value){% else %}max(observed_value){% endif %} as observed_value,
    max(threshold_value) as threshold_value, count(*) filter (where failed) as failing_rows,
    '{{ description }}' as description
from ({{ dq_rows(id) }}) checks
group by report_month
union all
{% endfor %}
{% for field in ['pending_orders','voided_orders','null_customer_key_orders','direct_or_organic_share','meta_sentinel_cells'] %}
select report_month, '{{ field }}', 'exclusion', 'info', 'pass',
    coalesce({{ field }}, 0), null, 0, '{{ field | replace("_"," ") }}'
from diagnostics
{% if not loop.last %}union all{% endif %}
{% endfor %}

select date, reporting_ends, campaign_id from {{ ref('stg_meta_ads') }}
where reporting_ends is distinct from date

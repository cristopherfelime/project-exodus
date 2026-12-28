-- Constant examples protect adapter behavior across DuckDB upgrades.
with examples as (
    select {{ to_reporting_tz("'2026-12-01 03:30:00 +0000'", 'America/New_York') }} as local_time,
        {{ to_reporting_tz("'2026-12-01T03:30:00Z'", 'America/New_York') }} as iso_time,
        {{ url_decode_compat("'A+B%20%7C%2F%26%3D%2B%2D%5F%2520Z'") }} as decoded,
        {{ parse_utm("'/?x=1& UTM_Source =IG#&utm_source=google'", 'utm_source') }} as source_key,
        {{ parse_utm("'/?utm_medium=Paid%2520Search'", 'utm_medium') }} as medium_key,
        {{ parse_utm("'/?utm_campaign=A%26B%3DC#ignored'", 'utm_campaign') }} as campaign_key,
        {{ parse_money("'US$ 1,234.56'") }} as money_value,
        {{ parse_pct("'4.21 %'") }} as pct_value,
        {{ parse_int("'--'") }} as sentinel,
        {{ safe_divide('1','2') }} as fraction,
        {{ safe_divide('1','0') }} as undefined_ratio
)
select * from examples
where local_time is distinct from timestamp '2026-11-30 22:30:00'
   or iso_time is distinct from local_time
   or decoded is distinct from 'A B |/&=+-_ Z'
   or source_key is distinct from 'meta'
   or medium_key is distinct from 'cpc'
   or campaign_key is distinct from 'a_b_c'
   or money_value is distinct from 1234.56
   or pct_value is null or abs(pct_value - 0.0421) > 0.0000001
   or sentinel is not null or fraction is distinct from 0.5 or undefined_ratio is not null

{{ config(severity='error') }}

{% for mart in ['monthly_kpis','channel_matrix','meta_campaigns','google_campaigns','product_refund_health','dq_scorecard'] %}
-- depends_on: {{ ref('mart_' ~ mart) }}
{% endfor %}
select table_schema, table_name, column_name from information_schema.columns
where lower(table_name) like 'mart!_%' escape '!'
  and (lower(column_name) in ('name','billing_name','shipping_name','customer_name','customer_key','first_name','last_name')
       or lower(column_name) like '%email%' or lower(column_name) like '%phone%'
       or lower(column_name) like '%address%')

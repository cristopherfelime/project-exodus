{% macro export_mart_parquet() %}
    {% if execute %}
        copy (select * from {{ this }})
        to '{{ parquet_root() }}/marts/{{ this.name }}.parquet' (format parquet)
    {% endif %}
{% endmacro %}

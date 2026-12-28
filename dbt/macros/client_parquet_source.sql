{% macro parquet_root() -%}
    {{ return((var('exodus_clients_root') ~ '/' ~ var('exodus_client_slug') ~ '/parquet') | replace("'", "''")) }}
{%- endmacro %}

{% macro client_parquet_source(source_name) -%}
    read_parquet('{{ parquet_root() }}/raw/{{ source_name }}.parquet')
{%- endmacro %}

{% macro client_manifest_path() -%}
    {{ parquet_root() }}/raw/_ingest_manifest.json
{%- endmacro %}

{% macro client_manifest() -%}
    read_json_auto('{{ client_manifest_path() }}')
{%- endmacro %}

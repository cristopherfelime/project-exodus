{{ config(severity='warn') }}

select * from ({{ dq_rows(13) }}) checks where failed

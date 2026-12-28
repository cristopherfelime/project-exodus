{{ config(severity='warn') }}

select * from ({{ dq_rows(16) }}) checks where failed

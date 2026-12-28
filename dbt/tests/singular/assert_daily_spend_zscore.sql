{{ config(severity='warn') }}

select * from ({{ dq_rows(14) }}) checks where failed

{{ config(severity='warn') }}

select * from ({{ dq_rows(20) }}) checks where failed

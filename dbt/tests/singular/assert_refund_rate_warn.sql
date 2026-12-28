{{ config(severity='warn') }}

select * from ({{ dq_rows(17) }}) checks where failed

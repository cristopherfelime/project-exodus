{{ config(severity='warn') }}

select * from ({{ dq_rows(15) }}) checks where failed

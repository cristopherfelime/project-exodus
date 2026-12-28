{{ config(severity='warn') }}

select * from ({{ dq_rows(21) }}) checks where failed

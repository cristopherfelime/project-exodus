{{ config(severity='warn') }}

select * from ({{ dq_rows(19) }}) checks where failed

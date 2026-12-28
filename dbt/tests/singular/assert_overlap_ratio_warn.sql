{{ config(severity='warn') }}

select * from ({{ dq_rows(11) }}) checks where failed

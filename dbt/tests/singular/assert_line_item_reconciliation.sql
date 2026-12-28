{{ config(severity='error') }}

select * from ({{ dq_rows(8) }}) checks where failed

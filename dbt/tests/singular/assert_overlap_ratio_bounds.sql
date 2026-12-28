{{ config(severity='error') }}

select * from ({{ dq_rows(10) }}) checks where failed

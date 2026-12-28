{{ config(severity='error') }}

select * from ({{ dq_rows(12) }}) checks where failed

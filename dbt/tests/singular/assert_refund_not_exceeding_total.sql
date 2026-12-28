{{ config(severity='error') }}

select * from ({{ dq_rows(9) }}) checks where failed

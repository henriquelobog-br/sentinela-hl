-- 061_verificacao.sql: UMA consulta, somente leitura, apos a 061.
-- Esperado: 8 linhas (4 tabelas x anon, authenticated), todas com
-- privs = SELECT. Nenhuma linha com PUBLIC.
select table_name, grantee, string_agg(privilege_type, ',' order by privilege_type) as privs from information_schema.role_table_grants where table_schema = 'public' and table_name in ('ocean_scientific_indicators', 'ocean_scientific_indicator_history', 'ocean_scientific_indicator_runs', 'ocean_scientific_indicator_series') and grantee in ('anon', 'authenticated', 'PUBLIC') group by 1, 2 order by 1, 2;

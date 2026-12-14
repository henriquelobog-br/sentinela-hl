-- 053_verificacao.sql: UMA consulta (somente leitura). Esperado: todas as linhas com ok = true.
with t(n) as (values ('climate_marine_heat_stations'), ('climate_marine_heat_vs_daily'), ('climate_marine_heat_vs_annual'),
  ('climate_marine_heat_mhw_daily'), ('climate_marine_heat_mhw_events'), ('climate_marine_heat_global_daily'),
  ('climate_marine_heat_global_annual'), ('climate_marine_heat_map'))
select 'tabelas' checagem, count(c.oid)::text resultado, '8' esperado, count(c.oid) = 8 ok
  from t left join pg_class c on c.relname = t.n and c.relnamespace = 'public'::regnamespace
union all
select 'rls_ligado', count(*) filter (where c.relrowsecurity)::text, '8', count(*) filter (where c.relrowsecurity) = 8
  from t join pg_class c on c.relname = t.n and c.relnamespace = 'public'::regnamespace
union all
select 'policies', count(*)::text, '0', count(*) = 0 from pg_policies p join t on p.tablename = t.n
union all
select 'grants_anon_auth', count(*)::text, '0', count(*) = 0 from information_schema.role_table_grants g
  join t on g.table_name = t.n where g.grantee in ('anon', 'authenticated', 'PUBLIC')
union all
select 'grants_service_role', count(*)::text, '25', count(*) = 25 from information_schema.role_table_grants g
  join t on g.table_name = t.n where g.grantee = 'service_role'
union all
select 'funcao_sem_execute', (not has_function_privilege('anon', 'public.climate_marine_heat_on_update()', 'execute')
  and not has_function_privilege('authenticated', 'public.climate_marine_heat_on_update()', 'execute'))::text, 'true',
  not has_function_privilege('anon', 'public.climate_marine_heat_on_update()', 'execute')
  and not has_function_privilege('authenticated', 'public.climate_marine_heat_on_update()', 'execute');

-- 055_verificacao.sql: UMA consulta (somente leitura) apos a 055. Esperado: todas as linhas com ok = true.
with t(n) as (values ('climate_ohc_series'), ('climate_ohc_revisions'), ('climate_sea_level_series'),
  ('climate_sea_level_vlm'), ('climate_sea_level_regional'), ('climate_sea_level_revisions')),
g as (select g.table_name, g.grantee, g.privilege_type from information_schema.role_table_grants g join t on g.table_name = t.n
  where g.table_schema = 'public'),
x(v) as (select string_agg(table_name || ':' || privs, ' ' order by table_name) from (select table_name,
  string_agg(privilege_type, ',' order by privilege_type) privs from g where grantee = 'service_role' group by table_name) s),
e(v) as (values ('climate_ohc_revisions:INSERT climate_ohc_series:INSERT,SELECT,UPDATE'
  || ' climate_sea_level_regional:INSERT,SELECT,UPDATE climate_sea_level_revisions:INSERT'
  || ' climate_sea_level_series:INSERT,SELECT,UPDATE climate_sea_level_vlm:INSERT,SELECT,UPDATE')),
f(v) as (values (not has_function_privilege('anon', 'public.climate_ohc_series_on_update()', 'execute')
  and not has_function_privilege('authenticated', 'public.climate_ohc_series_on_update()', 'execute')
  and not has_function_privilege('anon', 'public.climate_sea_level_series_on_update()', 'execute')
  and not has_function_privilege('authenticated', 'public.climate_sea_level_series_on_update()', 'execute')))
select 'tabelas' checagem, count(c.oid)::text resultado, '6' esperado, count(c.oid) = 6 ok
  from t left join pg_class c on c.relname = t.n and c.relnamespace = 'public'::regnamespace
union all
select 'rls_ligado', count(*) filter (where c.relrowsecurity)::text, '6', count(*) filter (where c.relrowsecurity) = 6
  from t join pg_class c on c.relname = t.n and c.relnamespace = 'public'::regnamespace
union all
select 'policies', count(*)::text, '0', count(*) = 0 from pg_policies p join t on p.tablename = t.n
union all
select 'grants_anon_auth', count(*)::text, '0', count(*) = 0 from g where grantee in ('anon', 'authenticated', 'PUBLIC')
union all
select 'grants_service_role', count(*)::text, '14', count(*) = 14 from g where grantee = 'service_role'
union all
select 'service_role_por_tabela', x.v, e.v, x.v = e.v from x, e
union all
select 'service_role_excessos', count(*)::text, '0', count(*) = 0 from g
  where grantee = 'service_role' and privilege_type not in ('SELECT', 'INSERT', 'UPDATE')
union all
select 'funcoes_sem_execute', f.v::text, 'true', f.v from f;

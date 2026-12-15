-- 059_verificacao.sql: UMA consulta, somente leitura, apos a 059.
-- Esperado: 8 linhas, todas com ok = true.
with t(n) as (values
  ('climate_fisheries_capture_annual'),
  ('climate_fisheries_top_countries'),
  ('climate_fisheries_stock_status'),
  ('climate_fisheries_capture_revisions')),
c as (select c.* from t join pg_class c
  on c.relname = t.n
  and c.relnamespace = 'public'::regnamespace),
g as (select g.table_name, g.grantee, g.privilege_type
  from information_schema.role_table_grants g
  join t on g.table_name = t.n
  where g.table_schema = 'public'),
s as (select table_name,
  string_agg(privilege_type, ',' order by privilege_type) p
  from g where grantee = 'service_role'
  group by table_name),
x(v) as (select string_agg(
  replace(table_name, 'climate_fisheries_', '') || ':' || p,
  ' ' order by table_name) from s),
r(a) as (values ('anon'), ('authenticated'),
  ('service_role')),
f(o) as (values
  ('public.climate_fisheries_capture_on_update()'::regprocedure))
select 'tabelas' checagem, count(*)::text resultado,
  '4' esperado, count(*) = 4 ok from c
union all
select 'rls_ligado', count(*)::text, '4', count(*) = 4
  from c where c.relrowsecurity
union all
select 'policies', count(*)::text, '0', count(*) = 0
  from pg_policies p join t on p.tablename = t.n
union all
select 'grants_anon_auth', count(*)::text, '0', count(*) = 0
  from g where grantee in ('anon', 'authenticated', 'PUBLIC')
union all
select 'service_role', x.v, '10 grants', x.v =
  'capture_annual:INSERT,SELECT,UPDATE'
  || ' capture_revisions:INSERT'
  || ' stock_status:INSERT,SELECT,UPDATE'
  || ' top_countries:INSERT,SELECT,UPDATE'
  from x
union all
select 'funcoes_sem_execute', count(*)::text, '0', count(*) = 0
  from r, f where has_function_privilege(r.a, f.o, 'execute')
union all
select 'sequencia_fechada', count(*)::text, '0', count(*) = 0
  from r where has_sequence_privilege(r.a,
  'public.climate_fisheries_capture_revisions_id_seq',
  'usage,select,update')
union all
select 'triggers', count(*)::text, '1', count(*) = 1
  from pg_trigger where not tgisinternal
  and tgrelid = 'public.climate_fisheries_capture_annual'::regclass;

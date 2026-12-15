-- 056_verificacao.sql: UMA consulta (somente leitura) apos a 056. Esperado: todas as linhas com ok = true.
with t(n) as (values ('climate_acidification_series'), ('climate_acidification_revisions'), ('climate_atm_co2_monthly')),
g as (select g.table_name, g.grantee, g.privilege_type from information_schema.role_table_grants g join t on g.table_name = t.n where g.table_schema = 'public'),
x(v) as (select string_agg(table_name || ':' || p, ' ' order by table_name) from (select table_name, string_agg(privilege_type, ',' order by privilege_type) p from g where grantee = 'service_role' group by table_name) s),
r(a) as (values ('anon'), ('authenticated'), ('service_role'))
select 'tabelas' checagem, count(c.oid)::text resultado, '3' esperado, count(c.oid) = 3 ok from t left join pg_class c on c.relname = t.n and c.relnamespace = 'public'::regnamespace
union all select 'rls_ligado', count(*) filter (where c.relrowsecurity)::text, '3', count(*) filter (where c.relrowsecurity) = 3 from t join pg_class c on c.relname = t.n and c.relnamespace = 'public'::regnamespace
union all select 'policies', count(*)::text, '0', count(*) = 0 from pg_policies p join t on p.tablename = t.n
union all select 'grants_anon_auth', count(*)::text, '0', count(*) = 0 from g where grantee in ('anon', 'authenticated', 'PUBLIC')
union all select 'service_role_por_tabela', x.v, 'climate_acidification_revisions:INSERT climate_acidification_series:INSERT,SELECT,UPDATE climate_atm_co2_monthly:INSERT,SELECT,UPDATE', x.v = 'climate_acidification_revisions:INSERT climate_acidification_series:INSERT,SELECT,UPDATE climate_atm_co2_monthly:INSERT,SELECT,UPDATE' from x
union all select 'funcao_sem_execute', (count(*) = 0)::text, 'true', count(*) = 0 from r where has_function_privilege(r.a, 'public.climate_acidification_series_on_update()', 'execute')
union all select 'sequencia_fechada', (count(*) = 0)::text, 'true', count(*) = 0 from r where has_sequence_privilege(r.a, 'public.climate_acidification_revisions_id_seq', 'usage,select,update')
union all select 'trigger', count(*)::text, '1', count(*) = 1 from pg_trigger where tgrelid = 'public.climate_acidification_series'::regclass and not tgisinternal;

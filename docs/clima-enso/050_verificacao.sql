-- Verificacao read-only da migracao 050 (Fase ENSO). Rodar no Supabase -> projeto bugnxcgvnnxxfwnzskbm -> SQL Editor.
-- Nada aqui altera dados.

-- 1) RLS ligado nas duas tabelas (esperado: 2 linhas com relrowsecurity = true)
select relname, relrowsecurity
  from pg_class
 where oid in ('public.climate_enso_seasonal'::regclass, 'public.climate_enso_revisions'::regclass);

-- 2) Nenhuma policy (esperado: 0)
select count(*) as policies
  from pg_policies
 where schemaname = 'public' and tablename in ('climate_enso_seasonal', 'climate_enso_revisions');

-- 3) Nenhum privilegio para anon/authenticated/public (esperado: 0 linhas)
select grantee, table_name, privilege_type
  from information_schema.role_table_grants
 where table_schema = 'public'
   and table_name in ('climate_enso_seasonal', 'climate_enso_revisions')
   and grantee in ('anon', 'authenticated', 'PUBLIC');

-- 4) Privilegios do service_role (esperado: seasonal inclui INSERT, SELECT, UPDATE; revisions inclui INSERT, SELECT).
--    Observacao: os default privileges do Supabase podem ter dado outros privilegios ao service_role
--    (ex.: DELETE, TRUNCATE), como acontece na 049; isso nao afeta anon/authenticated (consulta 3).
select table_name, string_agg(privilege_type, ', ' order by privilege_type) as privs
  from information_schema.role_table_grants
 where table_schema = 'public'
   and table_name in ('climate_enso_seasonal', 'climate_enso_revisions')
   and grantee = 'service_role'
 group by table_name;

-- 5) Trigger instalado (esperado: 1 linha, climate_enso_seasonal_on_update)
select tgname from pg_trigger
 where tgrelid = 'public.climate_enso_seasonal'::regclass and not tgisinternal;

-- 6) Depois do primeiro run real do workflow: contagem por serie
--    (esperado com os arquivos de 14/12/2026: RONI 922 e ONI 922, centro 1950-01 -> 2026-10)
select series_key, count(*), min(center_month), max(center_month),
       sum(case when is_provisional then 1 else 0 end) as provisorias
  from public.climate_enso_seasonal
 group by series_key
 order by series_key;

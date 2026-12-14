-- Verificacao read-only da migracao 051 (Fase OHC). Rodar no Supabase -> projeto bugnxcgvnnxxfwnzskbm -> SQL Editor.
-- Nada aqui altera dados.

-- 1) RLS ligado nas duas tabelas (esperado: 2 linhas com relrowsecurity = true)
select relname, relrowsecurity
  from pg_class
 where oid in ('public.climate_ohc_series'::regclass, 'public.climate_ohc_revisions'::regclass);

-- 2) Nenhuma policy (esperado: 0)
select count(*) as policies
  from pg_policies
 where schemaname = 'public' and tablename in ('climate_ohc_series', 'climate_ohc_revisions');

-- 3) Nenhum privilegio para anon/authenticated/public nas tabelas (esperado: 0 linhas)
select grantee, table_name, privilege_type
  from information_schema.role_table_grants
 where table_schema = 'public'
   and table_name in ('climate_ohc_series', 'climate_ohc_revisions')
   and grantee in ('anon', 'authenticated', 'PUBLIC');

-- 3b) Nenhum EXECUTE da funcao do trigger para anon/authenticated/public (esperado: 0 linhas)
select grantee, privilege_type
  from information_schema.routine_privileges
 where routine_schema = 'public' and routine_name = 'climate_ohc_series_on_update'
   and grantee in ('anon', 'authenticated', 'PUBLIC');

-- 4) Privilegios do service_role (esperado: series inclui INSERT, SELECT, UPDATE; revisions inclui INSERT, SELECT).
--    Observacao: os default privileges do Supabase podem ter dado outros privilegios ao service_role
--    (ex.: DELETE, TRUNCATE), como acontece na 049/050; isso nao afeta anon/authenticated (consulta 3).
select table_name, string_agg(privilege_type, ', ' order by privilege_type) as privs
  from information_schema.role_table_grants
 where table_schema = 'public'
   and table_name in ('climate_ohc_series', 'climate_ohc_revisions')
   and grantee = 'service_role'
 group by table_name;

-- 5) Trigger instalado (esperado: 1 linha, climate_ohc_series_on_update)
select tgname from pg_trigger
 where tgrelid = 'public.climate_ohc_series'::regclass and not tgisinternal;

-- 6) Depois do primeiro run real do workflow: contagem por serie (esperado com os arquivos de 14/12/2026: 18 linhas, total 2198)
--    NCEI anual: 71 por bacia/camada (1955 -> 2025); NCEI trimestral 0-2000: 86 (2005Q1 -> 2026Q2);
--    NCEI trimestral 0-700: 286 (1955Q1 -> 2026Q2); JMA anual (so world): 71 em 0-700 e 71 em 0-2000.
select source_key, basin, layer, period_type, count(*), min(period_label), max(period_label),
       sum(case when is_provisional then 1 else 0 end) as provisorias
  from public.climate_ohc_series
 group by source_key, basin, layer, period_type
 order by source_key, basin, layer, period_type;

-- 7) Amostras (esperado: NCEI world 0-2000 2025 = 32.533 se 0.267; 2026Q2 = 33.777 se 0.725; JMA 0-2000 2025 = 50.97 ic95 2.49;
--    JMA 0-700 2025 = 33.38; NCEI pacific 0-2000 2025 = 11.772)
select source_key, basin, layer, period_label, value_1e22j, stderr_1e22j, ci95_1e22j, segment
  from public.climate_ohc_series
 where (basin, layer, period_label) in (('world', '0-2000', '2025'), ('world', '0-2000', '2026Q2'),
                                        ('world', '0-700', '2025'), ('pacific', '0-2000', '2025'))
 order by basin, layer, period_label, source_key;

-- 8) Depois da primeira carga: nenhuma revisao (esperado: 0)
select count(*) as revisoes from public.climate_ohc_revisions;

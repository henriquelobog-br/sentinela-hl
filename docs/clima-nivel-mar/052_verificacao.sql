-- Verificacao read-only da migracao 052 (Fase Nivel do Mar). Rodar no Supabase -> projeto bugnxcgvnnxxfwnzskbm -> SQL Editor.
-- Nada aqui altera dados.

-- 1) RLS ligado nas quatro tabelas (esperado: 4 linhas com relrowsecurity = true)
select relname, relrowsecurity
  from pg_class
 where oid in ('public.climate_sea_level_series'::regclass, 'public.climate_sea_level_vlm'::regclass,
               'public.climate_sea_level_regional'::regclass, 'public.climate_sea_level_revisions'::regclass);

-- 2) Nenhuma policy (esperado: 0)
select count(*) as policies
  from pg_policies
 where schemaname = 'public'
   and tablename in ('climate_sea_level_series', 'climate_sea_level_vlm', 'climate_sea_level_regional',
                     'climate_sea_level_revisions');

-- 3) Nenhum privilegio para anon/authenticated/public nas tabelas (esperado: 0 linhas)
select grantee, table_name, privilege_type
  from information_schema.role_table_grants
 where table_schema = 'public'
   and table_name in ('climate_sea_level_series', 'climate_sea_level_vlm', 'climate_sea_level_regional',
                      'climate_sea_level_revisions')
   and grantee in ('anon', 'authenticated', 'PUBLIC');

-- 3b) Nenhum EXECUTE da funcao do trigger para anon/authenticated/public (esperado: 0 linhas)
select grantee, privilege_type
  from information_schema.routine_privileges
 where routine_schema = 'public' and routine_name = 'climate_sea_level_series_on_update'
   and grantee in ('anon', 'authenticated', 'PUBLIC');

-- 4) Privilegios do service_role (esperado: series, vlm e regional incluem INSERT, SELECT, UPDATE;
--    revisions inclui INSERT, SELECT). Os default privileges do Supabase podem ter dado outros privilegios ao
--    service_role (ex.: DELETE, TRUNCATE), como na 049/050/051; isso nao afeta anon/authenticated (consulta 3).
select table_name, string_agg(privilege_type, ', ' order by privilege_type) as privs
  from information_schema.role_table_grants
 where table_schema = 'public'
   and table_name in ('climate_sea_level_series', 'climate_sea_level_vlm', 'climate_sea_level_regional',
                      'climate_sea_level_revisions')
   and grantee = 'service_role'
 group by table_name;

-- 5) Trigger instalado (esperado: 1 linha, climate_sea_level_series_on_update)
select tgname from pg_trigger
 where tgrelid = 'public.climate_sea_level_series'::regclass and not tgisinternal;

-- 6) Depois do primeiro run real do workflow: contagem por serie (esperado com os arquivos de 14/12/2026: 6 linhas, total 3128)
--    CU_GMSL global 1203 (1992-12-17 a 2026-06-27); PSMSL salvador 233 (1949-01 a 1968-12), canavieiras 144
--    (1952-01 a 1963-12), cananeia 615 (1954-03 a 2006-12), ilha_fiscal 674 (1963-02 a 2022-12);
--    UHSLC_FD salvador 259 (2004-10 a 2026-10).
select source_key, station_key, segment, count(*), min(period_start), max(period_start)
  from public.climate_sea_level_series
 group by source_key, station_key, segment
 order by source_key, station_key, segment;

-- 7) Amostras (esperado: CU 2026-06-27 = 98.849 e 1992-12-17 = -16.737; PSMSL salvador 1949-01 = 6884;
--    UHSLC salvador 2004-10 = 2233.1 e 2026-10 = 2085.18)
select source_key, station_key, period_start, value_mm, n_obs, release_label
  from public.climate_sea_level_series
 where (source_key, station_key, period_start) in (('CU_GMSL', 'global', date '2026-06-27'),
                                                   ('CU_GMSL', 'global', date '1992-12-17'),
                                                   ('PSMSL_RLR', 'salvador', date '1949-01-01'),
                                                   ('UHSLC_FD', 'salvador', date '2004-10-01'),
                                                   ('UHSLC_FD', 'salvador', date '2026-10-01'))
 order by source_key, station_key, period_start;

-- 8) GNSS (esperado: 7 estacoes; aprovadas SSA1, SAVO, ONRJ; aplicadas SSA1 em salvador e ONRJ em ilha_fiscal)
select gnss_site, gauge_station_key, distance_km, up_mm_yr, up_sigma_mm_yr, resid_sd_mm, usable, applied, reason
  from public.climate_sea_level_vlm
 order by gauge_station_key nulls last, distance_km;

-- 9) Painel regional (esperado: 12 linhas = 5 CU_MAP + 3 CCI_L4 + 4 CCI_VS)
select product, count(*) from public.climate_sea_level_regional group by product order by product;

-- 10) Depois da primeira carga: nenhuma revisao (esperado: 0)
select count(*) as revisoes from public.climate_sea_level_revisions;

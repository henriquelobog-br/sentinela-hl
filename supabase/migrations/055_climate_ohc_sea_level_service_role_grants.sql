-- 055_climate_ohc_sea_level_service_role_grants.sql
-- Correcao da 051 (OHC) e da 052 (nivel do mar): o Supabase da ALL ao service_role por default privileges
-- em tabelas novas do schema public. A 051/052 revogaram de public/anon/authenticated mas nao do service_role,
-- que ficou com 7 permissoes por tabela (6 tabelas = 42).
-- Aqui o service_role volta ao minimo que o codigo usa:
--   series/vlm/regional: select, insert, update (leitura + upsert on_conflict) = 3 cada;
--   revisions: insert (so o trigger SECURITY INVOKER grava; nenhum codigo le) = 1 cada.
--   Total = 3 + 1 + 3 + 3 + 3 + 1 = 14.
-- As sequencias identity das revisions nao precisam de grant: o INSERT de identity nao exige USAGE na sequencia.
-- Nao muda RLS, policies, anon nem authenticated. Idempotente.

begin;

revoke all on public.climate_ohc_series from service_role;
revoke all on public.climate_ohc_revisions from service_role;
revoke all on public.climate_sea_level_series from service_role;
revoke all on public.climate_sea_level_vlm from service_role;
revoke all on public.climate_sea_level_regional from service_role;
revoke all on public.climate_sea_level_revisions from service_role;

grant select, insert, update on public.climate_ohc_series to service_role;
grant insert on public.climate_ohc_revisions to service_role;
grant select, insert, update on public.climate_sea_level_series to service_role;
grant select, insert, update on public.climate_sea_level_vlm to service_role;
grant select, insert, update on public.climate_sea_level_regional to service_role;
grant insert on public.climate_sea_level_revisions to service_role;

commit;

-- 054_climate_marine_heat_service_role_grants.sql
-- Correcao da 053: o Supabase da ALL ao service_role por default privileges em tabelas novas do schema public.
-- A 053 revogou de public/anon/authenticated mas nao do service_role, que ficou com 7 permissoes por tabela (56).
-- Aqui o service_role volta ao minimo que o pipeline usa: select, insert, update (e delete so em mhw_events) = 25.
-- Nao muda RLS, policies, anon nem authenticated. Idempotente.

begin;

revoke all on public.climate_marine_heat_stations from service_role;
revoke all on public.climate_marine_heat_vs_daily from service_role;
revoke all on public.climate_marine_heat_vs_annual from service_role;
revoke all on public.climate_marine_heat_mhw_daily from service_role;
revoke all on public.climate_marine_heat_mhw_events from service_role;
revoke all on public.climate_marine_heat_global_daily from service_role;
revoke all on public.climate_marine_heat_global_annual from service_role;
revoke all on public.climate_marine_heat_map from service_role;

grant select, insert, update on public.climate_marine_heat_stations to service_role;
grant select, insert, update on public.climate_marine_heat_vs_daily to service_role;
grant select, insert, update on public.climate_marine_heat_vs_annual to service_role;
grant select, insert, update on public.climate_marine_heat_mhw_daily to service_role;
grant select, insert, update, delete on public.climate_marine_heat_mhw_events to service_role;
grant select, insert, update on public.climate_marine_heat_global_daily to service_role;
grant select, insert, update on public.climate_marine_heat_global_annual to service_role;
grant select, insert, update on public.climate_marine_heat_map to service_role;

commit;

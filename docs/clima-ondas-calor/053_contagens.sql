-- 053_contagens.sql: UMA consulta (somente leitura) para depois da primeira execucao real.
select 'estacoes' tabela, count(*) linhas, min(last_obs_date)::text inicio, max(last_obs_date)::text fim from public.climate_marine_heat_stations
union all select 'vs_diario', count(*), min(obs_date)::text, max(obs_date)::text from public.climate_marine_heat_vs_daily
union all select 'vs_anual', count(*), min(year)::text, max(year)::text from public.climate_marine_heat_vs_annual
union all select 'mhw_diario', count(*), min(obs_date)::text, max(obs_date)::text from public.climate_marine_heat_mhw_daily
union all select 'mhw_eventos', count(*), min(start_date)::text, max(start_date)::text from public.climate_marine_heat_mhw_events
union all select 'global_diario', count(*), min(obs_date)::text, max(obs_date)::text from public.climate_marine_heat_global_daily
union all select 'global_anual', count(*), min(year)::text, max(year)::text from public.climate_marine_heat_global_annual
union all select 'mapa', count(*), min(map_date)::text, max(map_date)::text from public.climate_marine_heat_map;

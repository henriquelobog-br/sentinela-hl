-- 049_climate_merra2_monthly.sql
-- Fase 3B de Clima (Grok): agregados mensais do MERRA-2 nativo (GES DISC v5.12.4),
-- medias ponderadas por area (cos(lat)) por regiao e variavel.
-- Seguranca: RLS fechado, zero policies, sem acesso anon/authenticated.
-- Somente service_role (pipeline server-side / GitHub Actions) le e escreve.

begin;

create table if not exists public.climate_merra2_monthly (
    year_month          date             not null,
    region_key          text             not null,
    region_label        text             not null,
    variable            text             not null,
    collection          text             not null,
    collection_version  text             not null default '5.12.4',
    doi                 text             not null,
    value               double precision not null,
    unit                text             not null,
    baseline_period     text,
    baseline_mean       double precision,
    anomaly             double precision,
    valid_cells         integer          not null,
    total_cells         integer          not null,
    area_weighted       boolean          not null default true,
    granule_name        text             not null,
    granule_url         text             not null,
    source_updated_at   timestamptz,
    ingested_at         timestamptz      not null default now(),
    constraint climate_merra2_monthly_key
        unique (year_month, region_key, variable),
    constraint climate_merra2_monthly_first_day
        check (extract(day from year_month) = 1),
    constraint climate_merra2_monthly_variable
        check (variable in ('T2M', 'PRECTOTCORR', 'DUEXTTAU', 'TOTEXTTAU')),
    constraint climate_merra2_monthly_collection
        check (collection in ('M2TMNXSLV', 'M2TMNXFLX', 'M2TMNXAER')),
    constraint climate_merra2_monthly_variable_collection
        check (
            (variable = 'T2M' and collection = 'M2TMNXSLV')
            or (variable = 'PRECTOTCORR' and collection = 'M2TMNXFLX')
            or (variable in ('DUEXTTAU', 'TOTEXTTAU') and collection = 'M2TMNXAER')
        ),
    constraint climate_merra2_monthly_version
        check (collection_version = '5.12.4'),
    constraint climate_merra2_monthly_cells
        check (total_cells > 0 and valid_cells > 0 and valid_cells <= total_cells),
    constraint climate_merra2_monthly_baseline_consistency
        check (
            (baseline_period is null and baseline_mean is null and anomaly is null)
            or (baseline_period = '1991-2020' and baseline_mean is not null and anomaly is not null)
        ),
    constraint climate_merra2_monthly_granule_url_https
        check (granule_url like 'https://data.gesdisc.earthdata.nasa.gov/%')
);

create index if not exists climate_merra2_monthly_series_idx
    on public.climate_merra2_monthly (region_key, variable, year_month desc);

alter table public.climate_merra2_monthly enable row level security;

revoke all on public.climate_merra2_monthly from public, anon, authenticated;
grant select, insert, update on public.climate_merra2_monthly to service_role;

comment on table public.climate_merra2_monthly is
    'MERRA-2 nativo (GES DISC 5.12.4) mensal: medias regionais/globais ponderadas por cos(lat). Escrita e leitura apenas server-side (service_role); RLS fechado sem policies; anomalia NULL ate a climatologia 1991-2020 estar carregada.';

commit;

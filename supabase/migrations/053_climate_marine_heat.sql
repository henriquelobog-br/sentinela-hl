-- 053_climate_marine_heat.sql
-- Fase Ondas de Calor Marinhas e Branqueamento (Grok).
-- NOAA Coral Reef Watch v3.1 (Skirving et al. 2020; doi:10.25921/6jgr-pt28):
--   * 7 estacoes virtuais 5 km do Brasil (valores NATIVOS da NOAA: SST, HotSpot e DHW no percentil 90, BAA 7 dias);
--   * estatistica global CALCULADA por nos: contagem diaria de pixels de recife em cada nivel do BAA de 8 categorias,
--     sobre a mascara oficial de recifes do CRW (Thermal History v3.5, reef_mask), desde 1985-03-25;
--   * mapa regional estatico de DHW (blocos de 0,25 grau, ultimo dia publicado).
-- NOAA OISST v2.1 (Huang et al. 2021): media diaria de 2 caixas e ondas de calor marinhas calculadas por nos
--   (Hobday et al. 2016, doi:10.1016/j.pocean.2015.12.014; categorias Hobday et al. 2018), linha de base 1983-2012.
-- Seguranca: RLS fechado, zero policies, sem acesso anon/authenticated.
-- Somente service_role (pipeline server-side / GitHub Actions e servidor do site) le e escreve.

begin;

create table if not exists public.climate_marine_heat_stations (
    station_key           text             not null,
    label                 text             not null,
    header_name           text             not null,
    center_lat            double precision not null,
    center_lon            double precision not null,
    lat_min               double precision not null,
    lat_max               double precision not null,
    lon_min               double precision not null,
    lon_max               double precision not null,
    mmm_c                 double precision not null,
    monthly_clim_c        double precision[] not null,
    first_dhw_date        date             not null,
    first_baa_date        date             not null,
    last_obs_date         date             not null,
    source_url            text             not null,
    source_sha256         text             not null,
    source_last_modified  timestamptz,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_marine_heat_stations_pkey primary key (station_key),
    constraint climate_marine_heat_stations_key check (station_key in (
        'abrolhos', 'todos_os_santos', 'costa_dos_corais', 'maracajau', 'fernando_de_noronha', 'buzios', 'trindade')),
    constraint climate_marine_heat_stations_url check (source_url = 'https://coralreefwatch.noaa.gov/product/vs/data/'
        || case station_key when 'abrolhos' then 'abrolhos_reefs' when 'trindade' then 'trinadade_martim_vaz'
                            else station_key end || '.txt'),
    constraint climate_marine_heat_stations_range check (
        mmm_c between 15 and 33 and array_length(monthly_clim_c, 1) = 12
        and lat_min < center_lat and center_lat < lat_max and lon_min < center_lon and center_lon < lon_max
        and first_dhw_date >= date '1985-01-01' and last_obs_date > first_baa_date),
    constraint climate_marine_heat_stations_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

create table if not exists public.climate_marine_heat_vs_daily (
    station_key    text             not null references public.climate_marine_heat_stations (station_key),
    obs_date       date             not null,
    sst_min_c      double precision not null,
    sst_max_c      double precision not null,
    sst_90hs_c     double precision not null,
    ssta_90hs_c    double precision not null,
    hotspot_90_c   double precision not null,
    dhw            double precision,
    baa_7d_max     smallint,
    source_sha256  text             not null,
    ingested_at    timestamptz      not null default now(),
    updated_at     timestamptz      not null default now(),
    constraint climate_marine_heat_vs_daily_pkey primary key (station_key, obs_date),
    constraint climate_marine_heat_vs_daily_date check (obs_date >= date '1985-01-01'),
    constraint climate_marine_heat_vs_daily_range check (
        sst_min_c between 5 and 36 and sst_max_c between 5 and 36 and sst_min_c <= sst_max_c
        and ssta_90hs_c between -10 and 10 and hotspot_90_c between 0 and 10
        and (dhw is null or dhw between 0 and 60) and (baa_7d_max is null or baa_7d_max between 0 and 7)),
    constraint climate_marine_heat_vs_daily_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

create table if not exists public.climate_marine_heat_vs_annual (
    station_key        text             not null references public.climate_marine_heat_stations (station_key),
    year               integer          not null,
    max_dhw            double precision not null,
    max_dhw_date       date             not null,
    max_baa            smallint         not null,
    days_alert1_plus   integer          not null,
    days_with_data     integer          not null,
    ingested_at        timestamptz      not null default now(),
    updated_at         timestamptz      not null default now(),
    constraint climate_marine_heat_vs_annual_pkey primary key (station_key, year),
    constraint climate_marine_heat_vs_annual_range check (
        year between 1985 and 2100 and extract(year from max_dhw_date) = year and max_dhw between 0 and 60
        and max_baa between 0 and 7 and days_with_data between 1 and 366
        and days_alert1_plus between 0 and days_with_data)
);

create table if not exists public.climate_marine_heat_mhw_daily (
    box_key        text             not null,
    obs_date       date             not null,
    sst_c          double precision not null,
    clim_c         double precision not null,
    p90_c          double precision not null,
    in_event       boolean          not null,
    category       smallint         not null,
    baseline       text             not null,
    source_url     text             not null,
    source_sha256  text             not null,
    ingested_at    timestamptz      not null default now(),
    updated_at     timestamptz      not null default now(),
    constraint climate_marine_heat_mhw_daily_pkey primary key (box_key, obs_date),
    constraint climate_marine_heat_mhw_daily_box check (box_key in ('abrolhos', 'costa_sul_ba')),
    constraint climate_marine_heat_mhw_daily_range check (
        obs_date >= date '1982-01-01' and sst_c between 15 and 33 and clim_c between 15 and 33
        and p90_c > clim_c and category between 0 and 4 and (category = 0 or in_event)),
    constraint climate_marine_heat_mhw_daily_provenance check (
        baseline = '1983-2012'
        and source_url = 'https://psl.noaa.gov/thredds/ncss/grid/Datasets/noaa.oisst.v2.highres/sst.day.mean.'
            || extract(year from obs_date)::int || '.nc?var=sst&north=-12&south=-21&west=319&east=325&horizStride=1'
            || '&time_start=' || extract(year from obs_date)::int || '-01-01T00:00:00Z&time_end='
            || extract(year from obs_date)::int || '-12-31T00:00:00Z&accept=netcdf'
        and source_sha256 ~ '^[0-9a-f]{64}$')
);

create table if not exists public.climate_marine_heat_mhw_events (
    box_key           text             not null,
    start_date        date             not null,
    end_date          date             not null,
    duration_days     integer          not null,
    peak_date         date             not null,
    intensity_max_c   double precision not null,
    intensity_mean_c  double precision not null,
    intensity_cum_c   double precision not null,
    category          smallint         not null,
    ongoing           boolean          not null,
    baseline          text             not null,
    ingested_at       timestamptz      not null default now(),
    updated_at        timestamptz      not null default now(),
    constraint climate_marine_heat_mhw_events_pkey primary key (box_key, start_date),
    constraint climate_marine_heat_mhw_events_box check (box_key in ('abrolhos', 'costa_sul_ba')),
    constraint climate_marine_heat_mhw_events_range check (
        duration_days >= 5 and end_date = start_date + (duration_days - 1)
        and peak_date between start_date and end_date and category between 1 and 4
        and intensity_max_c > 0 and intensity_max_c < 10 and baseline = '1983-2012')
);

create table if not exists public.climate_marine_heat_global_daily (
    obs_date       date        not null,
    n_reef         integer     not null,
    n_valid        integer     not null,
    n_level0       integer     not null,
    n_level1       integer     not null,
    n_level2       integer     not null,
    n_level3       integer     not null,
    n_level4       integer     not null,
    n_level5       integer     not null,
    n_level6       integer     not null,
    n_level7       integer     not null,
    source_url     text        not null,
    source_sha256  text        not null,
    mask_sha256    text        not null,
    ingested_at    timestamptz not null default now(),
    updated_at     timestamptz not null default now(),
    constraint climate_marine_heat_global_daily_pkey primary key (obs_date),
    constraint climate_marine_heat_global_daily_counts check (
        obs_date >= date '1985-03-25' and n_reef = 57504 and n_valid between 1 and n_reef
        and least(n_level0, n_level1, n_level2, n_level3, n_level4, n_level5, n_level6, n_level7) >= 0
        and n_level0 + n_level1 + n_level2 + n_level3 + n_level4 + n_level5 + n_level6 + n_level7 = n_valid),
    constraint climate_marine_heat_global_daily_provenance check (
        source_url = 'https://www.star.nesdis.noaa.gov/pub/sod/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/baa5/'
            || to_char(obs_date, 'YYYY') || '/ct5km_baa5_v3.1_' || to_char(obs_date, 'YYYYMMDD') || '.nc'
        and source_sha256 ~ '^[0-9a-f]{64}$'
        and mask_sha256 = 'f56c3c21cbd7289ab0585ac81bc5f8d3bad1588f68cc56ed1a53c6c2717a0ce3')
);

create table if not exists public.climate_marine_heat_global_annual (
    year                   integer          not null,
    n_days                 integer          not null,
    max_pct_alert          double precision not null,
    max_pct_alert_date     date             not null,
    mean_pct_alert         double precision not null,
    max_pct_warning_plus   double precision not null,
    ingested_at            timestamptz      not null default now(),
    updated_at             timestamptz      not null default now(),
    constraint climate_marine_heat_global_annual_pkey primary key (year),
    constraint climate_marine_heat_global_annual_range check (
        year between 1985 and 2100 and n_days between 1 and 366 and extract(year from max_pct_alert_date) = year
        and max_pct_alert between 0 and 100 and mean_pct_alert between 0 and max_pct_alert
        and max_pct_warning_plus between max_pct_alert and 100)
);

create table if not exists public.climate_marine_heat_map (
    cell_lat       numeric(6, 3)    not null,
    cell_lon       numeric(7, 3)    not null,
    map_date       date             not null,
    dhw_mean       double precision not null,
    dhw_max        double precision not null,
    n_px           smallint         not null,
    source_url     text             not null,
    source_sha256  text             not null,
    ingested_at    timestamptz      not null default now(),
    updated_at     timestamptz      not null default now(),
    constraint climate_marine_heat_map_pkey primary key (cell_lat, cell_lon),
    constraint climate_marine_heat_map_range check (
        cell_lat between -26 and 0 and cell_lon between -50 and -28
        and dhw_mean between 0 and 100 and dhw_max between dhw_mean and 100 and n_px between 1 and 25),
    constraint climate_marine_heat_map_provenance check (
        source_url = 'https://www.star.nesdis.noaa.gov/pub/sod/mecb/crw/data/5km/v3.1_op/nc/v1.0/daily/dhw/'
            || to_char(map_date, 'YYYY') || '/ct5km_dhw_v3.1_' || to_char(map_date, 'YYYYMMDD') || '.nc'
        and source_sha256 ~ '^[0-9a-f]{64}$')
);

create index if not exists climate_marine_heat_vs_daily_recent_idx
    on public.climate_marine_heat_vs_daily (station_key, obs_date desc);

-- updated_at so muda quando o conteudo muda (upsert repetido sem mudanca e no-op); ingested_at nunca muda.
create or replace function public.climate_marine_heat_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if (pg_catalog.to_jsonb(new) - 'updated_at' - 'ingested_at')
        is distinct from (pg_catalog.to_jsonb(old) - 'updated_at' - 'ingested_at') then
        new.updated_at := pg_catalog.now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_marine_heat_stations_on_update on public.climate_marine_heat_stations;
create trigger climate_marine_heat_stations_on_update before update on public.climate_marine_heat_stations
    for each row execute function public.climate_marine_heat_on_update();
drop trigger if exists climate_marine_heat_vs_daily_on_update on public.climate_marine_heat_vs_daily;
create trigger climate_marine_heat_vs_daily_on_update before update on public.climate_marine_heat_vs_daily
    for each row execute function public.climate_marine_heat_on_update();
drop trigger if exists climate_marine_heat_vs_annual_on_update on public.climate_marine_heat_vs_annual;
create trigger climate_marine_heat_vs_annual_on_update before update on public.climate_marine_heat_vs_annual
    for each row execute function public.climate_marine_heat_on_update();
drop trigger if exists climate_marine_heat_mhw_daily_on_update on public.climate_marine_heat_mhw_daily;
create trigger climate_marine_heat_mhw_daily_on_update before update on public.climate_marine_heat_mhw_daily
    for each row execute function public.climate_marine_heat_on_update();
drop trigger if exists climate_marine_heat_mhw_events_on_update on public.climate_marine_heat_mhw_events;
create trigger climate_marine_heat_mhw_events_on_update before update on public.climate_marine_heat_mhw_events
    for each row execute function public.climate_marine_heat_on_update();
drop trigger if exists climate_marine_heat_global_daily_on_update on public.climate_marine_heat_global_daily;
create trigger climate_marine_heat_global_daily_on_update before update on public.climate_marine_heat_global_daily
    for each row execute function public.climate_marine_heat_on_update();
drop trigger if exists climate_marine_heat_global_annual_on_update on public.climate_marine_heat_global_annual;
create trigger climate_marine_heat_global_annual_on_update before update on public.climate_marine_heat_global_annual
    for each row execute function public.climate_marine_heat_on_update();
drop trigger if exists climate_marine_heat_map_on_update on public.climate_marine_heat_map;
create trigger climate_marine_heat_map_on_update before update on public.climate_marine_heat_map
    for each row execute function public.climate_marine_heat_on_update();

alter table public.climate_marine_heat_stations enable row level security;
alter table public.climate_marine_heat_vs_daily enable row level security;
alter table public.climate_marine_heat_vs_annual enable row level security;
alter table public.climate_marine_heat_mhw_daily enable row level security;
alter table public.climate_marine_heat_mhw_events enable row level security;
alter table public.climate_marine_heat_global_daily enable row level security;
alter table public.climate_marine_heat_global_annual enable row level security;
alter table public.climate_marine_heat_map enable row level security;

revoke all on public.climate_marine_heat_stations from public, anon, authenticated;
revoke all on public.climate_marine_heat_vs_daily from public, anon, authenticated;
revoke all on public.climate_marine_heat_vs_annual from public, anon, authenticated;
revoke all on public.climate_marine_heat_mhw_daily from public, anon, authenticated;
revoke all on public.climate_marine_heat_mhw_events from public, anon, authenticated;
revoke all on public.climate_marine_heat_global_daily from public, anon, authenticated;
revoke all on public.climate_marine_heat_global_annual from public, anon, authenticated;
revoke all on public.climate_marine_heat_map from public, anon, authenticated;
revoke all on function public.climate_marine_heat_on_update() from public, anon, authenticated;

grant select, insert, update on public.climate_marine_heat_stations to service_role;
grant select, insert, update on public.climate_marine_heat_vs_daily to service_role;
grant select, insert, update on public.climate_marine_heat_vs_annual to service_role;
grant select, insert, update on public.climate_marine_heat_mhw_daily to service_role;
-- delete so nos eventos: um evento pode ser absorvido por outro (lacuna <= 2 dias) quando chegam dias novos.
grant select, insert, update, delete on public.climate_marine_heat_mhw_events to service_role;
grant select, insert, update on public.climate_marine_heat_global_daily to service_role;
grant select, insert, update on public.climate_marine_heat_global_annual to service_role;
grant select, insert, update on public.climate_marine_heat_map to service_role;

comment on table public.climate_marine_heat_stations is
    'Estacoes virtuais 5 km do NOAA CRW no Brasil (cabecalho: MMM, climatologia mensal, poligono). Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_marine_heat_vs_daily is
    'Serie diaria nativa das estacoes virtuais do NOAA CRW (SST, HotSpot e DHW no percentil 90; BAA maximo de 7 dias, 0-7). Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_marine_heat_vs_annual is
    'Resumo anual por estacao virtual (DHW maximo, dias em Alerta 1 ou acima), calculado do arquivo da NOAA. Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_marine_heat_mhw_daily is
    'Media diaria do OISST v2.1 por caixa com climatologia e limiar p90 (Hobday 2016, base 1983-2012) e categoria do dia. Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_marine_heat_mhw_events is
    'Ondas de calor marinhas (Hobday 2016; categorias Hobday 2018; base 1983-2012) por caixa OISST. Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_marine_heat_global_daily is
    'Contagem diaria de pixels de recife (mascara oficial CRW, 57.504 pixels) em cada nivel do BAA de 8 categorias. Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_marine_heat_global_annual is
    'Resumo anual da estatistica global do BAA (% de pixels de recife com dado em Alerta 1 ou acima). Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_marine_heat_map is
    'Mapa regional estatico de DHW (blocos de 0,25 grau do CRW 5 km, ultimo dia publicado). Apenas service_role; RLS fechado sem policies.';

commit;

-- 059_climate_fisheries.sql
-- Fase Pesca global (Grok): captura marinha anual da FAO e estado dos
-- estoques (SOFIA). Fonte da captura: FAO FishStat, Global capture
-- production (Capture_AAAA.N.N.zip), licenca CC BY 4.0 + termos da FAO.
-- Recorte: areas marinhas 18-88, animais aquaticos, toneladas.
-- Oceanos: ATLANTIC (18,21,27,31,34,41,47), MED_BLACK_SEA (37),
-- INDIAN (51,57), PACIFIC (61,67,71,77,81,87), SOUTHERN (48,58,88).
-- Estoques: % de estoques avaliados em niveis sustentaveis, transcrito
-- dos textos da SOFIA (URL e trecho literal por linha).
-- Seguranca: RLS ligado, zero policies; revoke de public, anon,
-- authenticated E service_role; depois grants minimos ao service_role
-- (10 no total). Sequencia e funcao do trigger sem privilegio.

begin;

create table if not exists public.climate_fisheries_capture_annual (
    series_key      text             not null,
    obs_year        integer          not null,
    catch_t         double precision not null,
    imputed_t       double precision not null,
    estimated_t     double precision not null,
    source_release  text             not null,
    source_url      text             not null,
    source_license  text             not null,
    source_sha256   text             not null,
    ingested_at     timestamptz      not null default now(),
    updated_at      timestamptz      not null default now(),
    constraint climate_fisheries_capture_annual_pkey
        primary key (series_key, obs_year),
    constraint climate_fisheries_capture_annual_range check (
        series_key in ('WORLD', 'ATLANTIC', 'MED_BLACK_SEA',
                       'INDIAN', 'PACIFIC', 'SOUTHERN')
        and obs_year between 1950 and 2100
        and catch_t between 0 and 200000000
        and imputed_t >= 0
        and estimated_t >= 0
        and imputed_t + estimated_t <= catch_t + 1
    ),
    constraint climate_fisheries_capture_annual_provenance check (
        source_license = 'CC-BY-4.0'
        and source_release ~ '^[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}$'
        and source_url = 'https://www.fao.org/fishery/static/Data/Capture_'
            || source_release || '.zip'
        and source_sha256 ~ '^[0-9a-f]{64}$'
        and obs_year < split_part(source_release, '.', 1)::integer
    )
);

create table if not exists public.climate_fisheries_top_countries (
    obs_year        integer          not null,
    rank            integer          not null,
    country_un      text             not null,
    country_iso3    text,
    country_name_en text             not null,
    catch_t         double precision not null,
    imputed_t       double precision not null,
    estimated_t     double precision not null,
    world_marine_t  double precision not null,
    source_release  text             not null,
    source_url      text             not null,
    source_license  text             not null,
    source_sha256   text             not null,
    ingested_at     timestamptz      not null default now(),
    updated_at      timestamptz      not null default now(),
    constraint climate_fisheries_top_countries_pkey
        primary key (obs_year, rank),
    constraint climate_fisheries_top_countries_range check (
        obs_year between 1950 and 2100
        and rank between 1 and 10
        and country_un ~ '^[0-9]{3}$'
        and (country_iso3 is null or country_iso3 ~ '^[A-Z]{3}$')
        and length(country_name_en) between 1 and 80
        and catch_t between 0 and world_marine_t
        and world_marine_t between 0 and 200000000
        and imputed_t >= 0
        and estimated_t >= 0
        and imputed_t + estimated_t <= catch_t + 1
    ),
    constraint climate_fisheries_top_countries_provenance check (
        source_license = 'CC-BY-4.0'
        and source_release ~ '^[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}$'
        and source_url = 'https://www.fao.org/fishery/static/Data/Capture_'
            || source_release || '.zip'
        and source_sha256 ~ '^[0-9a-f]{64}$'
        and obs_year < split_part(source_release, '.', 1)::integer
    )
);

create table if not exists public.climate_fisheries_stock_status (
    obs_year         integer          not null,
    method           text             not null,
    sustainable_pct  double precision not null,
    overfished_pct   double precision not null,
    source_edition   text             not null,
    source_url       text             not null,
    quote            text             not null,
    source_sha256    text             not null,
    ingested_at      timestamptz      not null default now(),
    updated_at       timestamptz      not null default now(),
    constraint climate_fisheries_stock_status_pkey
        primary key (obs_year, method),
    constraint climate_fisheries_stock_status_range check (
        obs_year between 1974 and 2100
        and method in ('FAO_1974_SERIES', 'FAO_2026_METHOD')
        and sustainable_pct between 0 and 100
        and overfished_pct = round((100 - sustainable_pct)::numeric, 1)
    ),
    constraint climate_fisheries_stock_status_provenance check (
        source_edition ~ '^SOFIA 20[0-9]{2}$'
        and split_part(source_edition, ' ', 2)::integer > obs_year
        and source_url ~ '^https://www\.fao\.org/3/[a-z0-9]+/online/'
        and length(quote) between 10 and 400
        and source_sha256 ~ '^[0-9a-f]{64}$'
    )
);

-- Trilha de revisoes: a FAO revisa anos anteriores a cada edicao.
create table if not exists public.climate_fisheries_capture_revisions (
    id           bigint generated always as identity primary key,
    series_key   text             not null,
    obs_year     integer          not null,
    old_value    double precision not null,
    new_value    double precision not null,
    old_source   text             not null,
    new_source   text             not null,
    revised_at   timestamptz      not null default now()
);

create index if not exists climate_fisheries_capture_revisions_key_idx
    on public.climate_fisheries_capture_revisions (series_key, obs_year);

create or replace function public.climate_fisheries_capture_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if new.catch_t is distinct from old.catch_t then
        insert into public.climate_fisheries_capture_revisions
            (series_key, obs_year, old_value, new_value,
             old_source, new_source)
        values (old.series_key, old.obs_year, old.catch_t, new.catch_t,
                old.source_release || ':' || left(old.source_sha256, 12),
                new.source_release || ':' || left(new.source_sha256, 12));
    end if;
    -- updated_at so muda quando o conteudo muda (upsert igual e no-op).
    if (new.catch_t, new.imputed_t, new.estimated_t, new.source_release,
        new.source_url, new.source_license, new.source_sha256)
        is distinct from
       (old.catch_t, old.imputed_t, old.estimated_t, old.source_release,
        old.source_url, old.source_license, old.source_sha256) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_fisheries_capture_on_update
    on public.climate_fisheries_capture_annual;
create trigger climate_fisheries_capture_on_update
    before update on public.climate_fisheries_capture_annual
    for each row execute function public.climate_fisheries_capture_on_update();

alter table public.climate_fisheries_capture_annual enable row level security;
alter table public.climate_fisheries_top_countries enable row level security;
alter table public.climate_fisheries_stock_status enable row level security;
alter table public.climate_fisheries_capture_revisions enable row level security;

revoke all on public.climate_fisheries_capture_annual
    from public, anon, authenticated, service_role;
revoke all on public.climate_fisheries_top_countries
    from public, anon, authenticated, service_role;
revoke all on public.climate_fisheries_stock_status
    from public, anon, authenticated, service_role;
revoke all on public.climate_fisheries_capture_revisions
    from public, anon, authenticated, service_role;
revoke all on sequence public.climate_fisheries_capture_revisions_id_seq
    from public, anon, authenticated, service_role;
revoke all on function public.climate_fisheries_capture_on_update()
    from public, anon, authenticated, service_role;

grant select, insert, update
    on public.climate_fisheries_capture_annual to service_role;
grant select, insert, update
    on public.climate_fisheries_top_countries to service_role;
grant select, insert, update
    on public.climate_fisheries_stock_status to service_role;
grant insert
    on public.climate_fisheries_capture_revisions to service_role;

comment on table public.climate_fisheries_capture_annual is
    'Captura marinha anual (FAO, animais aquaticos, t) por oceano e mundo.'
    ' CC BY 4.0. Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_fisheries_top_countries is
    'Top 10 paises da captura marinha no ultimo ano da FAO. CC BY 4.0.'
    ' Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_fisheries_stock_status is
    'Percentual de estoques avaliados em niveis sustentaveis (SOFIA/FAO).'
    ' Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_fisheries_capture_revisions is
    'Revisoes de valores ja gravados (trigger). Apenas service_role.';

commit;

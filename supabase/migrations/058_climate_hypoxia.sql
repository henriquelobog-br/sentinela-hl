-- 058_climate_hypoxia.sql
-- Fase Zonas mortas (Grok): serie anual da zona hipoxica do Golfo do Mexico (plataforma Louisiana-Texas).
-- Metrica: area de fundo com oxigenio dissolvido < 2 mg/L no cruzeiro de meio de verao (LUMCON/LSU).
-- Fontes com termos de republicacao verificados (15/12/2026):
--   1985-2014: GRIIDC R4.x264.000:0032, doi 10.7266/N7GF0RKZ, licenca CC0 (arquivo "O2 area.xlsx", km2).
--   2015 em diante: comunicados da NOAA (obra do governo dos EUA, dominio publico); valor publicado em
--   mi2 (ou km2 quando o comunicado da km2); conversao fixa 2,589988110336 registrada por linha.
-- 1989 (nao mapeado) e 2016 (so metade da area) NAO tem linha: nada e interpolado.
-- Baltico (SMHI) e Chesapeake (VIMS) ficaram de fora: valores anuais so em grafico/PDF, sem termos verificados.
-- Seguranca: RLS ligado, zero policies; revoke de public/anon/authenticated E do service_role, depois grants
-- minimos ao service_role: annual = select, insert, update; revisions = insert (so o trigger grava). Total 4.
-- Sequencia identity e funcao do trigger sem privilegio.

begin;

create table if not exists public.climate_hypoxia_annual (
    system_key            text             not null,
    obs_year              integer          not null,
    area_km2              double precision not null,
    published_value       double precision not null,
    published_unit        text             not null,
    km2_converted         boolean          not null,
    mapping_dates         text,
    source_kind           text             not null,
    source_url            text             not null,
    source_doi            text,
    source_license        text             not null,
    source_published_on   date,
    source_sha256         text             not null,
    note                  text,
    is_provisional        boolean          not null default false,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_hypoxia_annual_pkey primary key (system_key, obs_year),
    constraint climate_hypoxia_annual_range check (
        system_key = 'GULF_LATEX_SHELF'
        and obs_year between 1985 and 2100
        and area_km2 between 0 and 40000
        and published_value >= 0
    ),
    constraint climate_hypoxia_annual_unit check (
        (published_unit = 'km2' and not km2_converted and area_km2 = published_value)
        or (published_unit = 'sq_mi' and km2_converted
            and area_km2 = round(published_value * 2.589988110336))
    ),
    constraint climate_hypoxia_annual_provenance check (
        (source_kind = 'GRIIDC_CC0'
            and source_license = 'CC0-1.0'
            and source_doi = '10.7266/N7GF0RKZ'
            and source_url = 'https://data.griidc.org/data/R4.x264.000:0032'
            and obs_year between 1985 and 2014
            and published_unit = 'km2')
        or (source_kind = 'NOAA_RELEASE'
            and source_license = 'US-Gov-PD'
            and source_doi is null
            and source_url ~ '^https://www\.noaa\.gov/(media|news)-release/[a-z0-9-]+$'
            and obs_year >= 2015
            and source_published_on is not null)
    ),
    constraint climate_hypoxia_annual_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

-- Trilha de revisoes: valor ja gravado que muda (arquivo GRIIDC novo ou correcao de comunicado).
create table if not exists public.climate_hypoxia_revisions (
    id           bigint generated always as identity primary key,
    system_key   text             not null,
    obs_year     integer          not null,
    old_value    double precision not null,
    new_value    double precision not null,
    old_source   text             not null,
    new_source   text             not null,
    revised_at   timestamptz      not null default now()
);

create index if not exists climate_hypoxia_revisions_key_idx
    on public.climate_hypoxia_revisions (system_key, obs_year);

create or replace function public.climate_hypoxia_annual_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if new.area_km2 is distinct from old.area_km2 then
        insert into public.climate_hypoxia_revisions (system_key, obs_year, old_value, new_value, old_source, new_source)
        values (old.system_key, old.obs_year, old.area_km2, new.area_km2,
                old.source_kind || ':' || left(old.source_sha256, 12), new.source_kind || ':' || left(new.source_sha256, 12));
    end if;
    -- updated_at so muda quando o conteudo muda (upsert repetido sem mudanca e no-op).
    if (new.area_km2, new.published_value, new.published_unit, new.km2_converted, new.mapping_dates, new.source_kind,
        new.source_url, new.source_doi, new.source_license, new.source_published_on, new.source_sha256, new.note,
        new.is_provisional)
        is distinct from
       (old.area_km2, old.published_value, old.published_unit, old.km2_converted, old.mapping_dates, old.source_kind,
        old.source_url, old.source_doi, old.source_license, old.source_published_on, old.source_sha256, old.note,
        old.is_provisional) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_hypoxia_annual_on_update on public.climate_hypoxia_annual;
create trigger climate_hypoxia_annual_on_update
    before update on public.climate_hypoxia_annual
    for each row execute function public.climate_hypoxia_annual_on_update();

alter table public.climate_hypoxia_annual enable row level security;
alter table public.climate_hypoxia_revisions enable row level security;

revoke all on public.climate_hypoxia_annual from public, anon, authenticated, service_role;
revoke all on public.climate_hypoxia_revisions from public, anon, authenticated, service_role;
revoke all on sequence public.climate_hypoxia_revisions_id_seq from public, anon, authenticated, service_role;
revoke all on function public.climate_hypoxia_annual_on_update() from public, anon, authenticated, service_role;

grant select, insert, update on public.climate_hypoxia_annual to service_role;
grant insert on public.climate_hypoxia_revisions to service_role;

comment on table public.climate_hypoxia_annual is
    'Area anual da zona hipoxica (O2 de fundo < 2 mg/L) do Golfo do Mexico, plataforma LA-TX (LUMCON/LSU). 1985-2014 GRIIDC CC0; 2015+ comunicados NOAA (dominio publico). Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_hypoxia_revisions is
    'Revisoes de areas ja gravadas (registradas por trigger). Apenas service_role (insert); RLS fechado sem policies.';

commit;

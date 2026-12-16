-- 060_climate_fisheries_areas.sql
-- Fase Mapa da pesca (Grok): captura marinha anual da FAO por area
-- principal de pesca (19 areas marinhas, 18-88), para o mapa com
-- seletor de ano. Mesma fonte, recorte e proveniencia da 059 (FAO
-- FishStat, Global capture production, CC BY 4.0 + termos da FAO).
-- Area sem registro num ano NAO tem linha (ausente, nunca zero).
-- Revisoes: trigger proprio grava na tabela de revisoes da 059
-- (series_key = 'AREA_' || fao_area); nenhuma sequencia nova.
-- Seguranca: RLS ligado, zero policies; revoke de public, anon,
-- authenticated E service_role; depois grants minimos ao service_role
-- (3: select, insert, update). Funcao do trigger sem privilegio.

begin;

create table if not exists public.climate_fisheries_capture_area_annual (
    fao_area        text             not null,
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
    constraint climate_fisheries_capture_area_annual_pkey
        primary key (fao_area, obs_year),
    constraint climate_fisheries_capture_area_annual_range check (
        fao_area in ('18', '21', '27', '31', '34', '37', '41',
                     '47', '48', '51', '57', '58', '61', '67',
                     '71', '77', '81', '87', '88')
        and obs_year between 1950 and 2100
        and catch_t between 0 and 200000000
        and imputed_t >= 0
        and estimated_t >= 0
        and imputed_t + estimated_t <= catch_t + 1
    ),
    constraint climate_fisheries_capture_area_annual_provenance check (
        source_license = 'CC-BY-4.0'
        and source_release ~ '^[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}$'
        and source_url = 'https://www.fao.org/fishery/static/Data/Capture_'
            || source_release || '.zip'
        and source_sha256 ~ '^[0-9a-f]{64}$'
        and obs_year < split_part(source_release, '.', 1)::integer
    )
);

-- Trigger: grava revisao quando catch_t muda; updated_at so muda quando
-- o conteudo muda (upsert igual e no-op); ingested_at nunca muda.
create or replace function public.climate_fisheries_area_on_update()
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
        values ('AREA_' || old.fao_area, old.obs_year,
                old.catch_t, new.catch_t,
                old.source_release || ':' || left(old.source_sha256, 12),
                new.source_release || ':' || left(new.source_sha256, 12));
    end if;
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

drop trigger if exists climate_fisheries_area_on_update
    on public.climate_fisheries_capture_area_annual;
create trigger climate_fisheries_area_on_update
    before update on public.climate_fisheries_capture_area_annual
    for each row execute function public.climate_fisheries_area_on_update();

alter table public.climate_fisheries_capture_area_annual
    enable row level security;

revoke all on public.climate_fisheries_capture_area_annual
    from public, anon, authenticated, service_role;
revoke all on function public.climate_fisheries_area_on_update()
    from public, anon, authenticated, service_role;

grant select, insert, update
    on public.climate_fisheries_capture_area_annual to service_role;

comment on table public.climate_fisheries_capture_area_annual is
    'Captura marinha anual (FAO, animais aquaticos, t) por area de pesca'
    ' (18-88). CC BY 4.0. Apenas service_role; RLS fechado sem policies.';

commit;

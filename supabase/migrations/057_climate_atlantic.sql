-- 057_climate_atlantic.sql
-- Fase Atlantico (Grok): AMOC a 26,5N (RAPID-MOCHA-WBTS) e indices TNA/TSA do Atlantico tropical (NOAA PSL).
-- RAPID v2024-2 (DOI 10.5285/5c39bf4e-5140-5546-e063-7086abc027bc): AMOC mensal = maximo da funcao de corrente em
--   profundidade (Sv, positivo = norte) + componentes Florida/Ekman/upper mid-ocean. Serie historica (~2 anos de
--   atraso); cada versao nova recalcula a serie inteira (revisoes registradas por trigger).
-- PSL TNA/TSA: anomalia mensal de TSM, HadISST1.1, base 1991-2020, SEM remocao de tendencia, desde 1948-01.
-- Nada e interpolado. O gradiente TNA-TSA nao e gravado (calculado no servidor do site).
-- Seguranca: RLS ligado, zero policies; revoke de public/anon/authenticated E do service_role (o Supabase da
-- ALL por default privileges), depois grants minimos ao service_role: amoc e sst = select, insert, update;
-- revisions = insert (so os triggers gravam). Total 7. Sequencia identity e funcoes dos triggers sem privilegio.

begin;

create table if not exists public.climate_amoc_monthly (
    series_key            text             not null,
    obs_month             date             not null,
    obs_mid_date          date             not null,
    amoc_sv               double precision not null,
    florida_straits_sv    double precision not null,
    ekman_sv              double precision not null,
    umo_sv                double precision not null,
    source_version        text             not null,
    source_doi            text             not null,
    source_url            text             not null,
    source_sha256         text             not null,
    layers_sha256         text             not null,
    source_last_modified  timestamptz,
    is_provisional        boolean          not null default false,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_amoc_monthly_pkey primary key (series_key, obs_month),
    constraint climate_amoc_monthly_range check (
        series_key = 'RAPID_26N'
        and extract(day from obs_month) = 1
        and date_trunc('month', obs_mid_date)::date = obs_month
        and obs_month between date '2004-04-01' and date '2100-01-01'
        and amoc_sv between 0 and 40
        and florida_straits_sv between 15 and 45
        and ekman_sv between -15 and 20
        and umo_sv between -35 and -5
    ),
    constraint climate_amoc_monthly_provenance check (
        source_version ~ '^v[0-9]{4}[.-][0-9a-z]{1,8}$'
        and source_doi ~ '^10\.5285/[0-9a-f-]{36}$'
        and source_url = 'https://rapid.ac.uk/sites/default/files/rapid_data/data/RAPID_transports_' || source_version || '.nc'
    ),
    constraint climate_amoc_monthly_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$' and layers_sha256 ~ '^[0-9a-f]{64}$')
);

create table if not exists public.climate_atlantic_sst_monthly (
    index_key             text             not null,
    obs_month             date             not null,
    anomaly_c             double precision not null,
    sst_product           text             not null,
    base_period           text             not null,
    source_url            text             not null,
    source_sha256         text             not null,
    source_last_modified  timestamptz,
    is_provisional        boolean          not null default false,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_atlantic_sst_monthly_pkey primary key (index_key, obs_month),
    constraint climate_atlantic_sst_monthly_range check (
        extract(day from obs_month) = 1
        and obs_month between date '1948-01-01' and date '2100-01-01'
        and anomaly_c between -3 and 3
        and sst_product = 'HadISST1.1'
        and base_period = '1991-2020'
    ),
    constraint climate_atlantic_sst_monthly_provenance check (
        (index_key = 'PSL_TNA' and source_url = 'https://psl.noaa.gov/data/correlation/tna.data')
        or (index_key = 'PSL_TSA' and source_url = 'https://psl.noaa.gov/data/correlation/tsa.data')
    ),
    constraint climate_atlantic_sst_monthly_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

-- Trilha de revisoes: versao nova do RAPID (serie inteira recalculada) ou revisao do HadISST no PSL.
create table if not exists public.climate_atlantic_revisions (
    id           bigint generated always as identity primary key,
    series_key   text             not null,
    obs_month    date             not null,
    old_value    double precision not null,
    new_value    double precision not null,
    old_version  text             not null,
    new_version  text             not null,
    revised_at   timestamptz      not null default now()
);

create index if not exists climate_atlantic_revisions_key_idx
    on public.climate_atlantic_revisions (series_key, obs_month);

create or replace function public.climate_amoc_monthly_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if new.amoc_sv is distinct from old.amoc_sv then
        insert into public.climate_atlantic_revisions (series_key, obs_month, old_value, new_value, old_version, new_version)
        values (old.series_key, old.obs_month, old.amoc_sv, new.amoc_sv, old.source_version, new.source_version);
    end if;
    -- updated_at so muda quando o conteudo muda (upsert repetido sem mudanca e no-op).
    if (new.obs_mid_date, new.amoc_sv, new.florida_straits_sv, new.ekman_sv, new.umo_sv, new.source_version,
        new.source_doi, new.source_url, new.source_sha256, new.layers_sha256, new.is_provisional)
        is distinct from
       (old.obs_mid_date, old.amoc_sv, old.florida_straits_sv, old.ekman_sv, old.umo_sv, old.source_version,
        old.source_doi, old.source_url, old.source_sha256, old.layers_sha256, old.is_provisional) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

create or replace function public.climate_atlantic_sst_monthly_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if new.anomaly_c is distinct from old.anomaly_c then
        insert into public.climate_atlantic_revisions (series_key, obs_month, old_value, new_value, old_version, new_version)
        values (old.index_key, old.obs_month, old.anomaly_c, new.anomaly_c, left(old.source_sha256, 12), left(new.source_sha256, 12));
    end if;
    if (new.anomaly_c, new.sst_product, new.base_period, new.source_url, new.source_sha256, new.is_provisional)
        is distinct from
       (old.anomaly_c, old.sst_product, old.base_period, old.source_url, old.source_sha256, old.is_provisional) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_amoc_monthly_on_update on public.climate_amoc_monthly;
create trigger climate_amoc_monthly_on_update
    before update on public.climate_amoc_monthly
    for each row execute function public.climate_amoc_monthly_on_update();

drop trigger if exists climate_atlantic_sst_monthly_on_update on public.climate_atlantic_sst_monthly;
create trigger climate_atlantic_sst_monthly_on_update
    before update on public.climate_atlantic_sst_monthly
    for each row execute function public.climate_atlantic_sst_monthly_on_update();

alter table public.climate_amoc_monthly enable row level security;
alter table public.climate_atlantic_sst_monthly enable row level security;
alter table public.climate_atlantic_revisions enable row level security;

revoke all on public.climate_amoc_monthly from public, anon, authenticated, service_role;
revoke all on public.climate_atlantic_sst_monthly from public, anon, authenticated, service_role;
revoke all on public.climate_atlantic_revisions from public, anon, authenticated, service_role;
revoke all on sequence public.climate_atlantic_revisions_id_seq from public, anon, authenticated, service_role;
revoke all on function public.climate_amoc_monthly_on_update() from public, anon, authenticated, service_role;
revoke all on function public.climate_atlantic_sst_monthly_on_update() from public, anon, authenticated, service_role;

grant select, insert, update on public.climate_amoc_monthly to service_role;
grant select, insert, update on public.climate_atlantic_sst_monthly to service_role;
grant insert on public.climate_atlantic_revisions to service_role;

comment on table public.climate_amoc_monthly is
    'AMOC mensal a 26,5N (RAPID-MOCHA-WBTS; maximo da funcao de corrente em profundidade, Sv) e componentes Florida/Ekman/UMO. Serie historica versionada (DOI por linha). Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_atlantic_sst_monthly is
    'Indices TNA e TSA do NOAA PSL (anomalia de TSM, HadISST1.1, base 1991-2020, sem remocao de tendencia). Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_atlantic_revisions is
    'Revisoes de AMOC/TNA/TSA ja gravados (registradas por trigger). Apenas service_role (insert); RLS fechado sem policies.';

commit;

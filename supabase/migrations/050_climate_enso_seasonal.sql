-- 050_climate_enso_seasonal.sql
-- Fase ENSO (Grok): indice ENSO por estacao trimestral (mes central) do NOAA CPC
-- (RONI oficial desde 01/02/2026 e ONI legado, ERSST.v6) + series de verificacao cruzada
-- (PSL Nino 3.4 ERSST.v6 base 1981-2010 e CPC OISST.v2.1 base 1991-2020, como media movel
-- centrada de 3 meses calculada pelo pipeline).
-- Seguranca: RLS fechado, zero policies, sem acesso anon/authenticated.
-- Somente service_role (pipeline server-side / GitHub Actions e servidor do site) le e escreve.

begin;

create table if not exists public.climate_enso_seasonal (
    series_key            text             not null,
    center_month          date             not null,
    season_code           text             not null,
    season_year           integer          not null,
    anomaly               double precision not null,
    sst_total             double precision,
    monthly_anomaly       double precision,
    unit                  text             not null default 'degC',
    sst_product           text             not null,
    base_period           text             not null,
    derivation            text             not null,
    source_url            text             not null,
    source_sha256         text             not null,
    source_last_modified  timestamptz,
    is_provisional        boolean          not null default false,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_enso_seasonal_pkey primary key (series_key, center_month),
    constraint climate_enso_seasonal_series
        check (series_key in ('RONI', 'ONI', 'PSL_NINO34', 'OISST_NINO34')),
    constraint climate_enso_seasonal_first_day
        check (extract(day from center_month) = 1),
    constraint climate_enso_seasonal_season
        check (season_code in ('DJF','JFM','FMA','MAM','AMJ','MJJ','JJA','JAS','ASO','SON','OND','NDJ')),
    constraint climate_enso_seasonal_season_month
        check (array_position(array['DJF','JFM','FMA','MAM','AMJ','MJJ','JJA','JAS','ASO','SON','OND','NDJ']::text[], season_code)
               = extract(month from center_month)::int),
    constraint climate_enso_seasonal_season_year
        check (season_year = extract(year from center_month)::int),
    constraint climate_enso_seasonal_range
        check (anomaly between -5 and 5 and (monthly_anomaly is null or monthly_anomaly between -5 and 5)),
    constraint climate_enso_seasonal_unit
        check (unit = 'degC'),
    constraint climate_enso_seasonal_provenance
        check (
            (series_key = 'RONI' and sst_product = 'ERSST.v6' and base_period = '1991-2020'
                and derivation = 'cpc_official' and sst_total is null and monthly_anomaly is null
                and source_url = 'https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt')
            or (series_key = 'ONI' and sst_product = 'ERSST.v6' and base_period = 'centered-30y-updated-5y'
                and derivation = 'cpc_official' and sst_total is not null and monthly_anomaly is null
                and source_url = 'https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt')
            or (series_key = 'PSL_NINO34' and sst_product = 'ERSST.v6' and base_period = '1981-2010'
                and derivation = 'sentinela_3m_running_mean' and sst_total is null and monthly_anomaly is not null
                and source_url = 'https://psl.noaa.gov/data/correlation/nina34.anom.data')
            or (series_key = 'OISST_NINO34' and sst_product = 'OISST.v2.1' and base_period = '1991-2020'
                and derivation = 'sentinela_3m_running_mean' and sst_total is null and monthly_anomaly is not null
                and source_url = 'https://www.cpc.ncep.noaa.gov/data/indices/sstoi.indices')
        ),
    constraint climate_enso_seasonal_sha256
        check (source_sha256 ~ '^[0-9a-f]{64}$')
);

create index if not exists climate_enso_seasonal_series_idx
    on public.climate_enso_seasonal (series_key, center_month desc);

-- Trilha de revisoes: o CPC avisa que valores recentes podem mudar por ate 2 meses.
create table if not exists public.climate_enso_revisions (
    id            bigint generated always as identity primary key,
    series_key    text             not null,
    center_month  date             not null,
    old_anomaly   double precision not null,
    new_anomaly   double precision not null,
    revised_at    timestamptz      not null default now()
);

create index if not exists climate_enso_revisions_series_idx
    on public.climate_enso_revisions (series_key, center_month);

create or replace function public.climate_enso_seasonal_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if new.anomaly is distinct from old.anomaly then
        insert into public.climate_enso_revisions (series_key, center_month, old_anomaly, new_anomaly)
        values (old.series_key, old.center_month, old.anomaly, new.anomaly);
    end if;
    -- updated_at so muda quando o conteudo muda (upsert repetido sem mudanca e no-op).
    if (new.anomaly, new.sst_total, new.monthly_anomaly, new.is_provisional, new.source_sha256)
        is distinct from (old.anomaly, old.sst_total, old.monthly_anomaly, old.is_provisional, old.source_sha256) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_enso_seasonal_on_update on public.climate_enso_seasonal;
create trigger climate_enso_seasonal_on_update
    before update on public.climate_enso_seasonal
    for each row execute function public.climate_enso_seasonal_on_update();

alter table public.climate_enso_seasonal enable row level security;
alter table public.climate_enso_revisions enable row level security;

revoke all on public.climate_enso_seasonal from public, anon, authenticated;
revoke all on public.climate_enso_revisions from public, anon, authenticated;
revoke all on function public.climate_enso_seasonal_on_update() from public, anon, authenticated;

grant select, insert, update on public.climate_enso_seasonal to service_role;
grant select, insert on public.climate_enso_revisions to service_role;

comment on table public.climate_enso_seasonal is
    'ENSO por estacao trimestral (mes central): RONI/ONI oficiais do NOAA CPC e series de verificacao cruzada (PSL Nino 3.4, CPC OISST Nino 3.4; media movel de 3 meses). Leitura/escrita apenas server-side (service_role); RLS fechado sem policies.';
comment on table public.climate_enso_revisions is
    'Revisoes de valores ENSO ja gravados (registradas por trigger). Apenas service_role; RLS fechado sem policies.';

commit;

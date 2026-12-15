-- 056_climate_acidification.sql
-- Fase acidificacao oceanica (Grok): pH e pCO2 da agua do mar na superficie + CO2 atmosferico (Mauna Loa).
-- HOT_ALOHA (Dore et al. 2009): produto oficial, media 0-30 dbar por cruzeiro; pH/pCO2/Omega PUBLICADOS
--   (calculados de DIC e TA pelo proprio HOT). Atraso tipico da fonte: 1-2 anos (serie historica).
-- BATS (BCO-DMO 3782, CC BY 4.0): garrafas <= 10 m com flag 2 (verified acceptable) em garrafa, profundidade,
--   temperatura, DIC e TA; media por cruzeiro; pH/pCO2/Omega DERIVADOS com PyCO2SYS nas opcoes do HOT.
-- Mauna Loa (NOAA GML): media mensal; meses interpolados pela NOAA ficam marcados e nao sao exibidos como dado.
-- Nada e interpolado nem extrapolado aqui. Tendencia usa pH in situ.
-- Seguranca: RLS ligado, zero policies; revoke de public/anon/authenticated E do service_role (o Supabase da
-- ALL por default privileges), depois grants minimos ao service_role: series e co2 = select, insert, update;
-- revisions = insert (so o trigger grava). Total 7. Sequencia identity e funcao do trigger sem privilegio algum
-- (o INSERT de identity nao exige USAGE; EXECUTE do trigger e checado so no create trigger, pelo dono).

begin;

create table if not exists public.climate_acidification_series (
    station_key           text             not null,
    cruise_id             integer          not null,
    depth_layer           text             not null,
    cruise_kind           text             not null,
    sample_date           date             not null,
    n_samples             integer,
    temp_c                double precision not null,
    salinity              double precision not null,
    dic_umolkg            double precision not null,
    ta_umolkg             double precision not null,
    po4_umolkg            double precision not null,
    si_umolkg             double precision not null,
    nutrients_assumed     boolean          not null,
    ph_total_insitu       double precision not null,
    ph_total_25c          double precision,
    pco2_insitu_uatm      double precision not null,
    omega_aragonite       double precision,
    ph_measured_insitu    double precision,
    ph_origin             text             not null,
    notes_codes           text,
    method_ref            text             not null,
    source_url            text             not null,
    source_sha256         text             not null,
    source_version        text             not null,
    source_last_modified  timestamptz,
    is_provisional        boolean          not null default false,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_acidification_series_pkey primary key (station_key, cruise_id),
    constraint climate_acidification_series_station check (station_key in ('HOT_ALOHA', 'BATS')),
    constraint climate_acidification_series_range check (
        cruise_id between 1 and 999999
        and sample_date between date '1988-01-01' and date '2100-01-01'
        and (n_samples is null or n_samples between 1 and 50)
        and temp_c between 10 and 35 and salinity between 33 and 38
        and dic_umolkg between 1800 and 2300 and ta_umolkg between 2100 and 2500
        and po4_umolkg between 0 and 5 and si_umolkg between 0 and 50
        and ph_total_insitu between 7.6 and 8.4
        and (ph_total_25c is null or ph_total_25c between 7.6 and 8.4)
        and pco2_insitu_uatm between 150 and 800
        and (omega_aragonite is null or omega_aragonite between 1 and 6)
        and (ph_measured_insitu is null or ph_measured_insitu between 7.6 and 8.4)
    ),
    constraint climate_acidification_series_provenance check (
        (station_key = 'HOT_ALOHA' and depth_layer = '0-30dbar' and cruise_kind = 'hot' and n_samples is null
            and ph_origin = 'published_calc_dic_ta' and method_ref = 'Dore et al. 2009'
            and (notes_codes is null or notes_codes ~ '^[a-z]+$')
            and source_url = 'https://hahana.soest.hawaii.edu/hot/hotco2/HOT_surface_CO2.txt')
        or (station_key = 'BATS' and depth_layer = '0-10m'
            and cruise_kind in ('bats_core', 'bats_bloom_a', 'bats_bloom_b') and n_samples is not null
            and ph_origin = 'derived_pyco2sys' and method_ref = 'Bates et al. 2014; BCO-DMO 3782'
            and ph_measured_insitu is null and notes_codes is null
            and ph_total_25c is not null and omega_aragonite is not null
            and source_version ~ '^BCO-DMO 3782 v[0-9]+ \([0-9]{4}-[0-9]{2}-[0-9]{2}\)$'
            and source_url ~ '^https://erddap\.bco-dmo\.org/erddap/tabledap/bcodmo_dataset_3782_v[0-9]+\.csv\?')
    ),
    constraint climate_acidification_series_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

create index if not exists climate_acidification_series_date_idx
    on public.climate_acidification_series (station_key, sample_date);

-- Trilha de revisoes: o HOT republica o arquivo inteiro e o BCO-DMO lanca versoes novas do BATS.
create table if not exists public.climate_acidification_revisions (
    id               bigint generated always as identity primary key,
    station_key      text             not null,
    cruise_id        integer          not null,
    old_ph           double precision not null,
    new_ph           double precision not null,
    old_pco2         double precision not null,
    new_pco2         double precision not null,
    old_dic          double precision not null,
    new_dic          double precision not null,
    old_ta           double precision not null,
    new_ta           double precision not null,
    old_version      text             not null,
    new_version      text             not null,
    revised_at       timestamptz      not null default now()
);

create index if not exists climate_acidification_revisions_key_idx
    on public.climate_acidification_revisions (station_key, cruise_id);

create or replace function public.climate_acidification_series_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if (new.ph_total_insitu, new.pco2_insitu_uatm, new.dic_umolkg, new.ta_umolkg)
        is distinct from (old.ph_total_insitu, old.pco2_insitu_uatm, old.dic_umolkg, old.ta_umolkg) then
        insert into public.climate_acidification_revisions
            (station_key, cruise_id, old_ph, new_ph, old_pco2, new_pco2, old_dic, new_dic, old_ta, new_ta,
             old_version, new_version)
        values (old.station_key, old.cruise_id, old.ph_total_insitu, new.ph_total_insitu, old.pco2_insitu_uatm,
                new.pco2_insitu_uatm, old.dic_umolkg, new.dic_umolkg, old.ta_umolkg, new.ta_umolkg,
                old.source_version, new.source_version);
    end if;
    -- updated_at so muda quando o conteudo muda (upsert repetido sem mudanca e no-op).
    if (new.sample_date, new.n_samples, new.temp_c, new.salinity, new.dic_umolkg, new.ta_umolkg, new.po4_umolkg,
        new.si_umolkg, new.nutrients_assumed, new.ph_total_insitu, new.ph_total_25c, new.pco2_insitu_uatm,
        new.omega_aragonite, new.ph_measured_insitu, new.notes_codes, new.source_url, new.source_sha256,
        new.source_version, new.is_provisional, new.cruise_kind)
        is distinct from
       (old.sample_date, old.n_samples, old.temp_c, old.salinity, old.dic_umolkg, old.ta_umolkg, old.po4_umolkg,
        old.si_umolkg, old.nutrients_assumed, old.ph_total_insitu, old.ph_total_25c, old.pco2_insitu_uatm,
        old.omega_aragonite, old.ph_measured_insitu, old.notes_codes, old.source_url, old.source_sha256,
        old.source_version, old.is_provisional, old.cruise_kind) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_acidification_series_on_update on public.climate_acidification_series;
create trigger climate_acidification_series_on_update
    before update on public.climate_acidification_series
    for each row execute function public.climate_acidification_series_on_update();

create table if not exists public.climate_atm_co2_monthly (
    source_key              text             not null,
    obs_month               date             not null,
    co2_ppm                 double precision not null,
    co2_deseasonalized_ppm  double precision,
    ndays                   integer,
    interpolated            boolean          not null,
    source_url              text             not null,
    source_sha256           text             not null,
    source_last_modified    timestamptz,
    is_provisional          boolean          not null default false,
    ingested_at             timestamptz      not null default now(),
    constraint climate_atm_co2_monthly_pkey primary key (source_key, obs_month),
    constraint climate_atm_co2_monthly_source check (
        source_key = 'NOAA_GML_MLO'
        and source_url = 'https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_mm_mlo.csv'
    ),
    constraint climate_atm_co2_monthly_range check (
        extract(day from obs_month) = 1
        and obs_month between date '1958-01-01' and date '2100-01-01'
        and co2_ppm between 250 and 600
        and (co2_deseasonalized_ppm is null or co2_deseasonalized_ppm between 250 and 600)
        and (ndays is null or ndays between 0 and 31)
        and (not interpolated or ndays is null)
    ),
    constraint climate_atm_co2_monthly_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

alter table public.climate_acidification_series enable row level security;
alter table public.climate_acidification_revisions enable row level security;
alter table public.climate_atm_co2_monthly enable row level security;

revoke all on public.climate_acidification_series from public, anon, authenticated, service_role;
revoke all on public.climate_acidification_revisions from public, anon, authenticated, service_role;
revoke all on public.climate_atm_co2_monthly from public, anon, authenticated, service_role;
revoke all on sequence public.climate_acidification_revisions_id_seq from public, anon, authenticated, service_role;
revoke all on function public.climate_acidification_series_on_update() from public, anon, authenticated, service_role;

grant select, insert, update on public.climate_acidification_series to service_role;
grant insert on public.climate_acidification_revisions to service_role;
grant select, insert, update on public.climate_atm_co2_monthly to service_role;

comment on table public.climate_acidification_series is
    'Acidificacao oceanica por cruzeiro: HOT ALOHA (0-30 dbar, pH/pCO2 publicados; Dore et al. 2009) e BATS (<= 10 m, flags 2, pH/pCO2 derivados com PyCO2SYS; BCO-DMO 3782). Serie historica (atraso 1-2 anos). Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_acidification_revisions is
    'Revisoes de pH/pCO2/DIC/TA ja gravados (registradas por trigger). Apenas service_role (insert); RLS fechado sem policies.';
comment on table public.climate_atm_co2_monthly is
    'CO2 atmosferico mensal de Mauna Loa (NOAA GML; ppm); meses interpolados marcados. Apenas service_role; RLS fechado sem policies.';

commit;

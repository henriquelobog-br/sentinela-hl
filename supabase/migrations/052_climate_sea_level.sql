-- 052_climate_sea_level.sql
-- Fase Nivel do Mar (Grok): valores NATIVOS, sem linha de base aplicada.
-- CU SLRG (primario; Nerem et al. 2018): nivel medio global por altimetria, mm, sazonal removida, GIA aplicada.
-- PSMSL RLR (Holgate et al. 2013) e UHSLC Fast Delivery (Caldwell et al. 2015): maregrafos, mm no datum de cada
--   segmento (segmentos nunca sao unidos). Decisao D3: todos os dados gravados iguais, sem marca de qualidade.
-- NGL MIDAS IGS20 (Blewitt et al. 2016): velocidade vertical do GNSS e resultado do controle de qualidade.
-- Painel regional: 5 resultados do mapa CU (por release) + 7 estaticos do ESA CCI.
-- A linha de base de exibicao (media de 1993; media do segmento) e aplicada no servidor do site.
-- Seguranca: RLS fechado, zero policies, sem acesso anon/authenticated.
-- Somente service_role (pipeline server-side / GitHub Actions e servidor do site) le e escreve.

begin;

create table if not exists public.climate_sea_level_series (
    source_key            text             not null,
    station_key           text             not null,
    segment               text             not null,
    period_type           text             not null,
    period_start          date             not null,
    period_center         numeric(10, 4)   not null,
    value_mm              double precision not null,
    n_obs                 integer,
    seasonal              text             not null,
    gia_applied           boolean          not null,
    release_label         text,
    source_url            text             not null,
    source_sha256         text             not null,
    source_last_modified  timestamptz,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_sea_level_series_pkey primary key (source_key, station_key, segment, period_type, period_start),
    constraint climate_sea_level_series_source check (source_key in ('CU_GMSL', 'PSMSL_RLR', 'UHSLC_FD')),
    constraint climate_sea_level_series_station check (
        station_key in ('global', 'salvador', 'canavieiras', 'cananeia', 'ilha_fiscal')
    ),
    constraint climate_sea_level_series_period_type check (period_type in ('tenday', 'month')),
    constraint climate_sea_level_series_period_center check (floor(period_center) = extract(year from period_start)),
    constraint climate_sea_level_series_n_obs check (n_obs is null or n_obs between 1 and 31),
    constraint climate_sea_level_series_provenance check (
        (source_key = 'CU_GMSL' and station_key = 'global' and segment = 'cu_gmsl' and period_type = 'tenday'
            and seasonal = 'removed' and gia_applied and n_obs is null
            and release_label ~ '^[0-9]{4}_rel[0-9]+$'
            and source_url = 'https://sealevel.colorado.edu/files/' || release_label || '/gmsl_'
                             || replace(release_label, '_', '') || '_seasons_rmvd.txt'
            and value_mm between -100 and 300)
        or (source_key = 'PSMSL_RLR' and period_type = 'month' and extract(day from period_start) = 1
            and seasonal = 'retained' and not gia_applied and n_obs is null and release_label is null
            and source_url = 'https://psmsl.org/data/obtaining/rlr.monthly.data/rlr_monthly.zip'
            and segment = case station_key when 'salvador' then 'psmsl_rlr_578' when 'canavieiras' then 'psmsl_rlr_699'
                                           when 'cananeia' then 'psmsl_rlr_726' when 'ilha_fiscal' then 'psmsl_rlr_1032' end
            and value_mm between 0 and 12000)
        or (source_key = 'UHSLC_FD' and station_key = 'salvador' and segment = 'uhslc_fd_d708'
            and period_type = 'month' and extract(day from period_start) = 1
            and seasonal = 'retained' and not gia_applied and n_obs between 20 and 31 and release_label is null
            and source_url = 'https://uhslc.soest.hawaii.edu/data/csv/fast/daily/d708.csv'
            and value_mm between 0 and 10000)
    ),
    constraint climate_sea_level_series_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

create index if not exists climate_sea_level_series_lookup_idx
    on public.climate_sea_level_series (station_key, source_key, segment, period_start);

create table if not exists public.climate_sea_level_vlm (
    gnss_site             text             not null,
    solution              text             not null,
    gauge_station_key     text,
    distance_km           numeric(8, 2),
    lat                   double precision not null,
    lon                   double precision not null,
    t_start               numeric(9, 4)    not null,
    t_end                 numeric(9, 4)    not null,
    years                 numeric(6, 2)    not null,
    n_epochs              integer          not null,
    n_steps               integer          not null,
    up_mm_yr              double precision not null,
    up_sigma_mm_yr        double precision not null,
    ols_mm_yr             double precision not null,
    resid_sd_mm           double precision not null,
    sub1_mm_yr            double precision,
    sub2_mm_yr            double precision,
    sub3_mm_yr            double precision,
    sub_range_mm_yr       double precision,
    usable                boolean          not null,
    applied               boolean          not null,
    reason                text             not null,
    midas_url             text             not null,
    midas_sha256          text             not null,
    tenv3_url             text             not null,
    tenv3_sha256          text             not null,
    source_last_modified  timestamptz,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_sea_level_vlm_pkey primary key (gnss_site, solution),
    constraint climate_sea_level_vlm_site check (gnss_site ~ '^[A-Z0-9]{4}$'),
    constraint climate_sea_level_vlm_solution check (solution = 'NGL_MIDAS_IGS20'),
    constraint climate_sea_level_vlm_gauge check (
        (gauge_station_key is null and distance_km is null)
        or (gauge_station_key in ('salvador', 'canavieiras', 'cananeia', 'ilha_fiscal') and distance_km >= 0)
    ),
    constraint climate_sea_level_vlm_applied check (
        not applied or (usable and gauge_station_key is not null and distance_km <= 10)
    ),
    constraint climate_sea_level_vlm_range check (
        up_mm_yr between -50 and 50 and up_sigma_mm_yr between 0 and 20 and resid_sd_mm >= 0
        and t_end > t_start and years > 0 and n_epochs >= 0 and n_steps >= 0
    ),
    constraint climate_sea_level_vlm_provenance check (
        midas_url = 'https://geodesy.unr.edu/gps_timeseries/IGS20/midas/midas.SA.txt'
        and tenv3_url = 'https://geodesy.unr.edu/gps_timeseries/IGS20/tenv3/IGS20/' || gnss_site || '.tenv3'
        and midas_sha256 ~ '^[0-9a-f]{64}$' and tenv3_sha256 ~ '^[0-9a-f]{64}$'
    )
);

create table if not exists public.climate_sea_level_regional (
    product               text             not null,
    region_key            text             not null,
    region_label          text             not null,
    window_start          numeric(9, 4)    not null,
    window_end            numeric(9, 4)    not null,
    change_cm             double precision,
    rate_mm_yr            double precision not null,
    rate_ci95_mm_yr       double precision,
    global_rate_mm_yr     double precision not null,
    global_ci95_mm_yr     double precision,
    diff_mm_yr            double precision not null,
    diff_ci95_mm_yr       double precision,
    n_pixels              integer,
    is_static             boolean          not null,
    release_label         text,
    method_note           text             not null,
    source_url            text             not null,
    source_sha256         text,
    source_last_modified  timestamptz,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_sea_level_regional_pkey primary key (product, region_key),
    constraint climate_sea_level_regional_product check (product in ('CU_MAP', 'CCI_L4', 'CCI_VS')),
    constraint climate_sea_level_regional_window check (window_end > window_start),
    constraint climate_sea_level_regional_range check (
        rate_mm_yr between -30 and 30 and global_rate_mm_yr between -30 and 30
        and (rate_ci95_mm_yr is null or rate_ci95_mm_yr between 0 and 30)
        and (n_pixels is null or n_pixels > 0)
    ),
    constraint climate_sea_level_regional_provenance check (
        (product = 'CU_MAP' and not is_static and change_cm is not null and rate_ci95_mm_yr is null
            and release_label ~ '^[0-9]{4}_rel[0-9]+$' and source_sha256 ~ '^[0-9a-f]{64}$'
            and source_url = 'https://sealevel.colorado.edu/files/Total%20Sea%20Level%20Change/cu_total_sea_level_change_'
                             || release_label || '.nc')
        or (product = 'CCI_L4' and is_static and rate_ci95_mm_yr is not null and source_sha256 is null
            and source_url = 'https://dap.ceda.ac.uk/neodc/esacci/sea_level/data/L4/MSLA/v2.0/')
        or (product = 'CCI_VS' and is_static and rate_ci95_mm_yr is not null and source_sha256 is null
            and source_url ~ '^https://dap\.ceda\.ac\.uk/neodc/esacci/sea_level/data/XTRACK_ALES_SLA/Trends_SelectedSites/v3\.0/ESACCI-SEALEVEL-IND-MSLTR-MERGED-R[0-9]+_JA_[0-9]{3}_[0-9]{2}-20250618-v3\.0\.nc$')
    )
);

-- Trilha de revisoes das series: nova release do CU, reprocessamento do PSMSL, Fast Delivery -> Research Quality.
create table if not exists public.climate_sea_level_revisions (
    id            bigint generated always as identity primary key,
    source_key    text             not null,
    station_key   text             not null,
    segment       text             not null,
    period_type   text             not null,
    period_start  date             not null,
    old_value     double precision not null,
    new_value     double precision not null,
    old_release   text,
    new_release   text,
    revised_at    timestamptz      not null default now()
);

create index if not exists climate_sea_level_revisions_series_idx
    on public.climate_sea_level_revisions (source_key, station_key, segment, period_type, period_start);

create or replace function public.climate_sea_level_series_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if new.value_mm is distinct from old.value_mm then
        insert into public.climate_sea_level_revisions
            (source_key, station_key, segment, period_type, period_start, old_value, new_value, old_release, new_release)
        values (old.source_key, old.station_key, old.segment, old.period_type, old.period_start,
                old.value_mm, new.value_mm, old.release_label, new.release_label);
    end if;
    -- updated_at so muda quando o conteudo muda (upsert repetido sem mudanca e no-op).
    if (new.value_mm, new.n_obs, new.period_center, new.release_label, new.source_url, new.source_sha256)
        is distinct from
       (old.value_mm, old.n_obs, old.period_center, old.release_label, old.source_url, old.source_sha256) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_sea_level_series_on_update on public.climate_sea_level_series;
create trigger climate_sea_level_series_on_update
    before update on public.climate_sea_level_series
    for each row execute function public.climate_sea_level_series_on_update();

alter table public.climate_sea_level_series enable row level security;
alter table public.climate_sea_level_vlm enable row level security;
alter table public.climate_sea_level_regional enable row level security;
alter table public.climate_sea_level_revisions enable row level security;

revoke all on public.climate_sea_level_series from public, anon, authenticated;
revoke all on public.climate_sea_level_vlm from public, anon, authenticated;
revoke all on public.climate_sea_level_regional from public, anon, authenticated;
revoke all on public.climate_sea_level_revisions from public, anon, authenticated;
revoke all on function public.climate_sea_level_series_on_update() from public, anon, authenticated;

grant select, insert, update on public.climate_sea_level_series to service_role;
grant select, insert, update on public.climate_sea_level_vlm to service_role;
grant select, insert, update on public.climate_sea_level_regional to service_role;
grant select, insert on public.climate_sea_level_revisions to service_role;

comment on table public.climate_sea_level_series is
    'Nivel do mar, valores nativos em mm: CU SLRG (GMSL, sazonal removida, GIA aplicada) e maregrafos PSMSL RLR/UHSLC Fast Delivery (datum de cada segmento). Leitura/escrita apenas server-side (service_role); RLS fechado sem policies.';
comment on table public.climate_sea_level_vlm is
    'Movimento vertical do terreno (NGL MIDAS IGS20) e controle de qualidade de cada estacao GNSS avaliada; applied = estacao usada para corrigir o maregrafo. Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_sea_level_regional is
    'Painel regional (Abrolhos/sul da Bahia): mapa CU por release + resultados estaticos do ESA CCI. Apenas service_role; RLS fechado sem policies.';
comment on table public.climate_sea_level_revisions is
    'Revisoes de valores de nivel do mar ja gravados (registradas por trigger). Apenas service_role; RLS fechado sem policies.';

commit;

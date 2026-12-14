-- 051_climate_ohc.sql
-- Fase OHC (Grok): conteudo de calor do oceano (10^22 J), valores NATIVOS.
-- NOAA NCEI (primario; Levitus et al. 2012): anomalia vs climatologia 1955-2006; 4 bacias (world, pacific,
--   atlantic, indian) x 2 camadas (0-700, 0-2000 m); anual (0-2000: congelado 1955-2004 + vivo 2005->) e trimestral.
-- JMA (verificacao cruzada; Ishii et al. 2017): Mundo, anual, desvio vs 1955; IC 95 % so em 0-2000.
-- A re-referencia para exibicao (1991-2020) e feita no servidor do site, nunca gravada aqui.
-- Seguranca: RLS fechado, zero policies, sem acesso anon/authenticated.
-- Somente service_role (pipeline server-side / GitHub Actions e servidor do site) le e escreve.

begin;

create table if not exists public.climate_ohc_series (
    source_key            text             not null,
    basin                 text             not null,
    layer                 text             not null,
    period_type           text             not null,
    period_start          date             not null,
    period_label          text             not null,
    period_center         numeric(9, 3)    not null,
    value_1e22j           double precision not null,
    stderr_1e22j          double precision,
    ci95_1e22j            double precision,
    nh_1e22j              double precision,
    nh_stderr_1e22j       double precision,
    sh_1e22j              double precision,
    sh_stderr_1e22j       double precision,
    reference_period      text             not null,
    method_ref            text             not null,
    segment               text             not null,
    source_url            text             not null,
    source_sha256         text             not null,
    source_last_modified  timestamptz,
    is_provisional        boolean          not null default false,
    ingested_at           timestamptz      not null default now(),
    updated_at            timestamptz      not null default now(),
    constraint climate_ohc_series_pkey primary key (source_key, basin, layer, period_type, period_start),
    constraint climate_ohc_series_source check (source_key in ('NCEI_OHC', 'JMA_OHC')),
    constraint climate_ohc_series_basin check (basin in ('world', 'pacific', 'atlantic', 'indian')),
    constraint climate_ohc_series_layer check (layer in ('0-700', '0-2000')),
    constraint climate_ohc_series_period_type check (period_type in ('annual', 'quarter')),
    constraint climate_ohc_series_period_start check (
        extract(day from period_start) = 1
        and ((period_type = 'annual' and extract(month from period_start) = 1)
             or (period_type = 'quarter' and extract(month from period_start) in (1, 4, 7, 10)))
    ),
    constraint climate_ohc_series_period_label check (
        (period_type = 'annual' and period_label = extract(year from period_start)::int::text)
        or (period_type = 'quarter'
            and period_label = extract(year from period_start)::int::text || 'Q'
                               || ((extract(month from period_start)::int + 2) / 3)::text)
    ),
    constraint climate_ohc_series_period_center check (floor(period_center) = extract(year from period_start)),
    constraint climate_ohc_series_range check (
        value_1e22j between -100 and 200
        and (stderr_1e22j is null or stderr_1e22j between 0 and 20)
        and (ci95_1e22j is null or ci95_1e22j between 0 and 20)
        and (nh_stderr_1e22j is null or nh_stderr_1e22j between 0 and 20)
        and (sh_stderr_1e22j is null or sh_stderr_1e22j between 0 and 20)
    ),
    constraint climate_ohc_series_provenance check (
        (source_key = 'NCEI_OHC' and reference_period = '1955-2006' and method_ref = 'Levitus et al. 2012'
            and stderr_1e22j is not null and ci95_1e22j is null
            and nh_1e22j is not null and nh_stderr_1e22j is not null
            and sh_1e22j is not null and sh_stderr_1e22j is not null
            and substring(source_url from 'h22-([wpai])0-') = case basin when 'world' then 'w' when 'pacific' then 'p'
                                                                  when 'atlantic' then 'a' else 'i' end
            and substring(source_url from 'h22-[wpai]0-([0-9]+)m') = case layer when '0-700' then '700' else '2000' end
            and (
                (segment = 'ncei_frozen_1955_2004' and period_type = 'annual' and layer = '0-2000'
                    and period_start < date '2005-01-01'
                    and source_url ~ '^https://www\.ncei\.noaa\.gov/data/oceans/woa/DATA_ANALYSIS/3M_HEAT_CONTENT/DATA/basin/3month/h22-[wpai]0-2000m\.dat$')
                or (segment = 'ncei_yearly' and period_type = 'annual'
                    and (layer = '0-700' or period_start >= date '2005-01-01')
                    and source_url ~ '^https://www\.ncei\.noaa\.gov/data/oceans/woa/DATA_ANALYSIS/3M_HEAT_CONTENT/DATA/basin/yearly/h22-[wpai]0-(700|2000)m\.dat$')
                or (segment = 'ncei_3month' and period_type = 'quarter'
                    and source_url ~ '^https://www\.ncei\.noaa\.gov/data/oceans/woa/DATA_ANALYSIS/3M_HEAT_CONTENT/DATA/basin/3month/h22-[wpai]0-(700|2000)m(1-3|4-6|7-9|10-12)\.dat$')
            ))
        or (source_key = 'JMA_OHC' and basin = 'world' and period_type = 'annual' and segment = 'jma_annual'
            and reference_period = '1955' and method_ref = 'Ishii et al. 2017'
            and stderr_1e22j is null and nh_1e22j is null and nh_stderr_1e22j is null
            and sh_1e22j is null and sh_stderr_1e22j is null
            and (layer = '0-2000' or ci95_1e22j is null)
            and source_url = 'https://www.data.jma.go.jp/kaiyou/data/english/ohc/ohc_global_1955.txt')
    ),
    constraint climate_ohc_series_sha256 check (source_sha256 ~ '^[0-9a-f]{64}$')
);

create index if not exists climate_ohc_series_lookup_idx
    on public.climate_ohc_series (basin, layer, period_type, source_key, period_start);

-- Trilha de revisoes: o NCEI reprocessa valores (Argo em modo atrasado, correcoes de XBT).
create table if not exists public.climate_ohc_revisions (
    id            bigint generated always as identity primary key,
    source_key    text             not null,
    basin         text             not null,
    layer         text             not null,
    period_type   text             not null,
    period_start  date             not null,
    old_value     double precision not null,
    new_value     double precision not null,
    old_stderr    double precision,
    new_stderr    double precision,
    revised_at    timestamptz      not null default now()
);

create index if not exists climate_ohc_revisions_series_idx
    on public.climate_ohc_revisions (source_key, basin, layer, period_type, period_start);

create or replace function public.climate_ohc_series_on_update()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if (new.value_1e22j, new.stderr_1e22j) is distinct from (old.value_1e22j, old.stderr_1e22j) then
        insert into public.climate_ohc_revisions
            (source_key, basin, layer, period_type, period_start, old_value, new_value, old_stderr, new_stderr)
        values (old.source_key, old.basin, old.layer, old.period_type, old.period_start,
                old.value_1e22j, new.value_1e22j, old.stderr_1e22j, new.stderr_1e22j);
    end if;
    -- updated_at so muda quando o conteudo muda (upsert repetido sem mudanca e no-op).
    if (new.value_1e22j, new.stderr_1e22j, new.ci95_1e22j, new.nh_1e22j, new.nh_stderr_1e22j, new.sh_1e22j,
        new.sh_stderr_1e22j, new.segment, new.source_url, new.is_provisional, new.source_sha256)
        is distinct from
       (old.value_1e22j, old.stderr_1e22j, old.ci95_1e22j, old.nh_1e22j, old.nh_stderr_1e22j, old.sh_1e22j,
        old.sh_stderr_1e22j, old.segment, old.source_url, old.is_provisional, old.source_sha256) then
        new.updated_at := now();
    else
        new.updated_at := old.updated_at;
    end if;
    new.ingested_at := old.ingested_at;
    return new;
end;
$$;

drop trigger if exists climate_ohc_series_on_update on public.climate_ohc_series;
create trigger climate_ohc_series_on_update
    before update on public.climate_ohc_series
    for each row execute function public.climate_ohc_series_on_update();

alter table public.climate_ohc_series enable row level security;
alter table public.climate_ohc_revisions enable row level security;

revoke all on public.climate_ohc_series from public, anon, authenticated;
revoke all on public.climate_ohc_revisions from public, anon, authenticated;
revoke all on function public.climate_ohc_series_on_update() from public, anon, authenticated;

grant select, insert, update on public.climate_ohc_series to service_role;
grant select, insert on public.climate_ohc_revisions to service_role;

comment on table public.climate_ohc_series is
    'Conteudo de calor do oceano (10^22 J), valores nativos: NOAA NCEI (base 1955-2006; 4 bacias x 0-700/0-2000 m; anual e trimestral) e JMA (Mundo, desvio vs 1955). Leitura/escrita apenas server-side (service_role); RLS fechado sem policies.';
comment on table public.climate_ohc_revisions is
    'Revisoes de valores de OHC ja gravados (registradas por trigger). Apenas service_role; RLS fechado sem policies.';

commit;

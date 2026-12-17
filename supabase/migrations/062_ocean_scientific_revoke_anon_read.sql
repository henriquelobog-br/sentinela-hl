-- 062_ocean_scientific_revoke_anon_read.sql
-- Etapa 2 do endurecimento das 4 tabelas ocean_scientific_*:
--   ocean_scientific_indicators, ocean_scientific_indicator_history,
--   ocean_scientific_indicator_runs, ocean_scientific_indicator_series.
-- Depois da 061, anon e authenticated ainda tem SELECT nessas tabelas,
-- e existem 4 policies de SELECT USING (true):
--   ocean_sci_ind_read     (indicators, anon+authenticated)
--   ocean_sci_series_read  (series, anon+authenticated)
--   ocean_sci_hist_read    (history, authenticated)
--   ocean_sci_runs_read    (runs, authenticated)
-- Esta etapa revoga o SELECT (tabela e colunas) de public, anon e
-- authenticated, e remove as 4 policies de leitura.
-- Endurecimento defensivo: revoga tambem EXECUTE de public, anon e
-- authenticated nas funcoes
--   public.ocean_scientific_indicator_apply_if_newer (27 argumentos)
--   public.ocean_scientific_indicators_manifest()
-- Consulta de information_schema.role_routine_grants feita pelo
-- Henrique (16/12): so postgres e service_role tem EXECUTE nelas.
-- O REVOKE nao muda nada hoje; impede que a permissao volte.
-- Por que nao quebra o /manifest: a Edge V12 le indicators e series pelo
-- PostgREST com a chave sb_secret_ "ocean_cron_*" de
-- SUPABASE_SECRET_KEYS (index.ts:239-247, 1464-1466; containment.ts:
-- 51-55, 73-79), que opera como service_role e ignora RLS. O site le
-- apenas o /manifest da Edge, sem chave, no servidor.
-- Nao mexe nos privilegios de service_role, no corpo das funcoes,
-- em sequences, nem desliga a RLS.
-- Idempotente e transacional.

begin;

revoke select
    on table
    public.ocean_scientific_indicators,
    public.ocean_scientific_indicator_history,
    public.ocean_scientific_indicator_runs,
    public.ocean_scientific_indicator_series
    from public, anon, authenticated;

-- Privilegios de coluna nao saem com o REVOKE de tabela; revoga explicitamente.
do $$
declare
    t text;
    cols text;
begin
    foreach t in array array[
        'ocean_scientific_indicators',
        'ocean_scientific_indicator_history',
        'ocean_scientific_indicator_runs',
        'ocean_scientific_indicator_series'
    ] loop
        select string_agg(quote_ident(a.attname), ', ' order by a.attnum)
          into cols
          from pg_attribute a
         where a.attrelid = format('public.%I', t)::regclass
           and a.attnum > 0
           and not a.attisdropped;
        if cols is not null then
            execute format(
                'revoke select (%s) on table public.%I from public, anon, authenticated',
                cols, t);
        end if;
    end loop;
end
$$;

drop policy if exists ocean_sci_ind_read on public.ocean_scientific_indicators;
drop policy if exists ocean_sci_series_read on public.ocean_scientific_indicator_series;
drop policy if exists ocean_sci_hist_read on public.ocean_scientific_indicator_history;
drop policy if exists ocean_sci_runs_read on public.ocean_scientific_indicator_runs;

-- Funcoes: assinatura de 27 argumentos conforme
-- docs/evidence/ocean/g04-b/r7-baseline-v12/rpc-evidence/
-- ocean_scientific_indicator_apply_if_newer.sql.txt:1.
revoke execute on function public.ocean_scientific_indicator_apply_if_newer(
    text, text, double precision, text, text, text, text,
    timestamp with time zone, timestamp with time zone,
    text, text, text, text, text, text, text, text, text, text,
    double precision, integer, integer, text, jsonb,
    bigint, boolean, jsonb
) from public, anon, authenticated;

revoke execute on function public.ocean_scientific_indicators_manifest()
    from public, anon, authenticated;

-- Verificacao final: aborta (e desfaz tudo) se ainda restar SELECT de
-- tabela ou de coluna para anon/authenticated, SELECT para PUBLIC,
-- qualquer policy nas 4 tabelas, RLS desligada, ou se service_role
-- perder SELECT. Aborta tambem se anon, authenticated ou PUBLIC
-- tiverem EXECUTE em alguma das duas funcoes (qualquer sobrecarga),
-- ou se service_role perder EXECUTE.
do $$
declare
    t text;
    r text;
    f record;
    resto text := '';
    n_apply integer := 0;
    n_manifest integer := 0;
begin
    foreach t in array array[
        'public.ocean_scientific_indicators',
        'public.ocean_scientific_indicator_history',
        'public.ocean_scientific_indicator_runs',
        'public.ocean_scientific_indicator_series'
    ] loop
        foreach r in array array['anon', 'authenticated'] loop
            if has_table_privilege(r, t, 'SELECT') then
                resto := resto || r || ' ' || t || ' SELECT; ';
            end if;
            if has_any_column_privilege(r, t, 'SELECT') then
                resto := resto || r || ' ' || t || ' SELECT de coluna; ';
            end if;
        end loop;
        if not has_table_privilege('service_role', t, 'SELECT') then
            resto := resto || 'service_role sem SELECT em ' || t || '; ';
        end if;
        if not (select c.relrowsecurity from pg_class c where c.oid = t::regclass) then
            resto := resto || 'RLS desligada em ' || t || '; ';
        end if;
    end loop;

    if exists (
        select 1
        from information_schema.role_table_grants g
        where g.table_schema = 'public'
          and g.table_name in (
              'ocean_scientific_indicators',
              'ocean_scientific_indicator_history',
              'ocean_scientific_indicator_runs',
              'ocean_scientific_indicator_series')
          and g.grantee = 'PUBLIC'
    ) then
        resto := resto || 'PUBLIC ainda com privilegio; ';
    end if;

    if exists (
        select 1
        from pg_policies p
        where p.schemaname = 'public'
          and p.tablename in (
              'ocean_scientific_indicators',
              'ocean_scientific_indicator_history',
              'ocean_scientific_indicator_runs',
              'ocean_scientific_indicator_series')
    ) then
        resto := resto || 'ainda existe policy nas 4 tabelas; ';
    end if;

    for f in
        select p.oid, p.proname, p.oid::regprocedure::text as sig
          from pg_proc p
          join pg_namespace n on n.oid = p.pronamespace
         where n.nspname = 'public'
           and p.proname in (
               'ocean_scientific_indicator_apply_if_newer',
               'ocean_scientific_indicators_manifest')
    loop
        if f.proname = 'ocean_scientific_indicator_apply_if_newer' then
            n_apply := n_apply + 1;
        else
            n_manifest := n_manifest + 1;
        end if;
        foreach r in array array['anon', 'authenticated'] loop
            if has_function_privilege(r, f.oid, 'EXECUTE') then
                resto := resto || r || ' EXECUTE ' || f.sig || '; ';
            end if;
        end loop;
        if exists (
            select 1
              from pg_proc p,
                   aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
             where p.oid = f.oid
               and a.grantee = 0
               and a.privilege_type = 'EXECUTE'
        ) then
            resto := resto || 'PUBLIC EXECUTE ' || f.sig || '; ';
        end if;
        if not has_function_privilege('service_role', f.oid, 'EXECUTE') then
            resto := resto || 'service_role sem EXECUTE ' || f.sig || '; ';
        end if;
    end loop;

    if n_apply <> 1 or n_manifest <> 1 then
        resto := resto || 'funcoes encontradas: apply_if_newer=' || n_apply
            || ', manifest=' || n_manifest || '; ';
    end if;

    if resto <> '' then
        raise exception '062: verificacao falhou: %', resto;
    end if;
end
$$;

commit;

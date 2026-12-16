-- 061_ocean_scientific_revoke_anon_write.sql
-- Etapa 1 do endurecimento das 4 tabelas ocean_scientific_*:
--   ocean_scientific_indicators, ocean_scientific_indicator_history,
--   ocean_scientific_indicator_runs, ocean_scientific_indicator_series.
-- Hoje anon e authenticated tem ALL (DELETE, INSERT, REFERENCES,
-- SELECT, TRIGGER, TRUNCATE, UPDATE) nessas 4 tabelas; a RLS ligada,
-- sem policy de escrita, e a unica barreira contra escrita.
-- Esta etapa revoga de public, anon e authenticated os privilegios
-- INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER e REFERENCES.
-- Mantem o SELECT e as 4 policies de leitura: serao fechados na
-- etapa 2, depois que o codigo da Edge Function V12 for versionado.
-- Nao mexe em service_role, funcoes, RPCs, sequences, RLS ou policies.
-- Idempotente e transacional.

begin;

revoke insert, update, delete, truncate, trigger, references
    on table
    public.ocean_scientific_indicators,
    public.ocean_scientific_indicator_history,
    public.ocean_scientific_indicator_runs,
    public.ocean_scientific_indicator_series
    from public, anon, authenticated;

-- Verificacao final: aborta (e desfaz tudo) se ainda restar algum
-- desses privilegios, inclusive privilegio de coluna, para anon,
-- authenticated ou PUBLIC.
do $$
declare
    t text;
    r text;
    p text;
    resto text := '';
begin
    foreach t in array array[
        'public.ocean_scientific_indicators',
        'public.ocean_scientific_indicator_history',
        'public.ocean_scientific_indicator_runs',
        'public.ocean_scientific_indicator_series'
    ] loop
        foreach r in array array['anon', 'authenticated'] loop
            foreach p in array array[
                'INSERT', 'UPDATE', 'DELETE',
                'TRUNCATE', 'TRIGGER', 'REFERENCES'
            ] loop
                if has_table_privilege(r, t, p) then
                    resto := resto || r || ' ' || t || ' ' || p
                        || '; ';
                end if;
            end loop;
            foreach p in array array[
                'INSERT', 'UPDATE', 'REFERENCES'
            ] loop
                if has_any_column_privilege(r, t, p) then
                    resto := resto || r || ' ' || t || ' coluna '
                        || p || '; ';
                end if;
            end loop;
        end loop;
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
          and g.privilege_type in (
              'INSERT', 'UPDATE', 'DELETE',
              'TRUNCATE', 'TRIGGER', 'REFERENCES')
    ) then
        resto := resto || 'PUBLIC com privilegio de escrita; ';
    end if;

    if resto <> '' then
        raise exception '061: privilegios restantes: %', resto;
    end if;
end
$$;

commit;

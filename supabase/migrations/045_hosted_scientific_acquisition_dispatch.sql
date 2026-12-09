-- 045_hosted_scientific_acquisition_dispatch.sql
-- Restricted pg_net dispatch bridge to the hosted Python acquisition runner.
-- The GitHub token remains encrypted in Vault and is never returned.

begin;

create or replace function public.dispatch_scientific_acquisition(
    p_tier text
)
returns bigint
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_request_id bigint;
    v_token text;
begin
    if p_tier is null
       or p_tier not in ('urgent', 'coastal', 'satellite', 'contextual') then
        raise exception 'invalid scientific acquisition tier';
    end if;

    select decrypted_secret
      into v_token
      from vault.decrypted_secrets
     where name = 'github_scientific_dispatch_token';

    if v_token is null or char_length(v_token) < 20 then
        raise exception 'hosted dispatch credential is unavailable';
    end if;

    select net.http_post(
        url := 'https://api.github.com/repos/henriquelobog-br/sentinela-hl/actions/workflows/scientific-acquisition.yml/dispatches',
        headers := jsonb_build_object(
            'Accept', 'application/vnd.github+json',
            'Authorization', 'Bearer ' || v_token,
            'Content-Type', 'application/json',
            'User-Agent', 'sentinelahub-scientific-acquisition',
            'X-GitHub-Api-Version', '2022-11-28'
        ),
        body := jsonb_build_object(
            'ref', 'main',
            'inputs', jsonb_build_object('tier', p_tier)
        ),
        timeout_milliseconds := 30000
    ) into v_request_id;

    return v_request_id;
end;
$$;

revoke all on function public.dispatch_scientific_acquisition(text)
    from public, anon, authenticated, service_role;

comment on function public.dispatch_scientific_acquisition(text) is
    'Postgres-owner-only bridge from pg_cron/pg_net to the hosted GitHub Actions scientific acquisition runner.';

commit;

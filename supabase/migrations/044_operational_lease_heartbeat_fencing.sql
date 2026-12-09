-- 044_operational_lease_heartbeat_fencing.sql
-- Additive safety controls for the degraded operational runner lease.
-- Adds heartbeat, bounded expiry, fencing and expiry-only safe takeover.
-- Does not change any scientific contract, R11 object, or collector behavior.

begin;

alter table raw.operational_run_leases
    add column if not exists heartbeat_at timestamptz not null default now(),
    add column if not exists expires_at timestamptz not null default now(),
    add column if not exists fencing_token bigint not null default 0;

alter table raw.operational_run_leases
    alter column heartbeat_at set default now(),
    alter column expires_at set default (now() + interval '30 minutes'),
    alter column fencing_token set default 0;

create index if not exists operational_run_leases_expires_at_idx
    on raw.operational_run_leases (expires_at);

-- Acquire with idempotent same-token refresh and expiry-only takeover.
-- A different holder can take over only after the current lease expired and
-- no pipeline run is marked running. Takeover increments the fencing token.
create or replace function public.acquire_operational_run_lease(
    p_lease_name text,
    p_token uuid,
    p_holder text
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_token uuid;
begin
    if p_token is null then
        raise exception 'operational lease token is required';
    end if;

    if p_lease_name is null
       or char_length(btrim(p_lease_name)) not between 1 and 120 then
        raise exception 'invalid operational lease name';
    end if;

    if p_holder is null
       or char_length(btrim(p_holder)) not between 1 and 120 then
        raise exception 'invalid operational lease holder';
    end if;

    if exists (
        select 1
        from raw.pipeline_runs
        where status = 'running'
    ) then
        return false;
    end if;

    insert into raw.operational_run_leases (
        lease_name,
        token,
        holder,
        acquired_at,
        heartbeat_at,
        expires_at,
        fencing_token
    )
    values (
        p_lease_name,
        p_token,
        p_holder,
        now(),
        now(),
        now() + interval '30 minutes',
        1
    )
    on conflict (lease_name) do update
       set token = excluded.token,
           holder = excluded.holder,
           acquired_at = case
               when raw.operational_run_leases.token = excluded.token
               then raw.operational_run_leases.acquired_at
               else excluded.acquired_at
           end,
           heartbeat_at = excluded.heartbeat_at,
           expires_at = excluded.expires_at,
           fencing_token = case
               when raw.operational_run_leases.token = excluded.token
               then raw.operational_run_leases.fencing_token
               else raw.operational_run_leases.fencing_token + 1
           end
     where raw.operational_run_leases.token = excluded.token
        or raw.operational_run_leases.expires_at <= now()
    returning token into v_token;

    return coalesce(v_token = p_token, false);
end;
$$;

-- Heartbeat: only the current token can extend the lease.
create or replace function public.heartbeat_operational_run_lease(
    p_lease_name text,
    p_token uuid
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_token uuid;
begin
    if p_token is null then
        raise exception 'operational lease token is required';
    end if;

    if p_lease_name is null
       or char_length(btrim(p_lease_name)) not between 1 and 120 then
        raise exception 'invalid operational lease name';
    end if;

    update raw.operational_run_leases
       set heartbeat_at = now(),
           expires_at = now() + interval '30 minutes'
     where lease_name = p_lease_name
       and token = p_token
    returning token into v_token;

    return coalesce(v_token = p_token, false);
end;
$$;

revoke all on function public.acquire_operational_run_lease(text, uuid, text)
    from public, anon, authenticated;
revoke all on function public.heartbeat_operational_run_lease(text, uuid)
    from public, anon, authenticated;

grant execute on function public.acquire_operational_run_lease(text, uuid, text)
    to service_role;
grant execute on function public.heartbeat_operational_run_lease(text, uuid)
    to service_role;

comment on column raw.operational_run_leases.heartbeat_at is
    'Last heartbeat from the owning token; informational for recovery.';
comment on column raw.operational_run_leases.expires_at is
    'Lease expiry. Takeover is allowed only after this instant and with no running pipeline.';
comment on column raw.operational_run_leases.fencing_token is
    'Monotonic token incremented on each takeover so stale holders can be detected.';
comment on function public.heartbeat_operational_run_lease(text, uuid) is
    'Extends the lease by 30 minutes only for the current owning token.';

commit;

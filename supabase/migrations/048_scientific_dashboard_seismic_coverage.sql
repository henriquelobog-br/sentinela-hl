-- 048_scientific_dashboard_seismic_coverage.sql
-- Adds explicit acquisition coverage to the seismic series so uncovered days
-- are never presented as a real zero. Replaces 047 function definition.
-- Read-only operational/scientific projection for the authenticated frontend.
-- No publication, validation, approval or curation capability is introduced.

begin;

create or replace function public.get_scientific_dashboard_health()
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
with source_map(collector, tier, scientific_area, source_name, schedule, acquisition_sla_hours, observation_sla_hours) as (
    values
      ('usgs','urgent','seismology','USGS','5 * * * *',2,6),
      ('nws-alerts','urgent','climate_science','NOAA/NWS','5 * * * *',2,6),
      ('usgs-volcano','urgent','volcanology','USGS HANS','5 * * * *',2,72),
      ('gdelt','urgent','scientific_geopolitics','GDELT 2.0','5 * * * *',2,2),
      ('donki','urgent','space_weather','NASA DONKI','5 * * * *',2,72),
      ('openmeteo-weather','coastal','climate_science','Open-Meteo Weather','25 */3 * * *',4,36),
      ('openmeteo-marine','coastal','oceanography','Open-Meteo Marine','25 */3 * * *',4,36),
      ('noaa-coops','coastal','oceanography','NOAA CO-OPS','25 */3 * * *',4,48),
      ('noaa-ndbc','coastal','oceanography','NOAA NDBC','25 */3 * * *',4,6),
      ('firms','coastal','environmental_monitoring+volcanology','NASA FIRMS','25 */3 * * *',4,6),
      ('cmr','satellite','atmospheric_science','NASA CMR','45 */6 * * *',8,8),
      ('gvp','contextual','volcanology','Smithsonian GVP','35 1 * * *',30,168)
), collector_health as (
    select
      m.*,
      lf.pipeline_run_id,
      lf.status as last_execution_status,
      lf.started_at as last_execution_at,
      lf.finished_at as last_acquisition_at,
      lf.records_received,
      lf.error_type,
      ls.finished_at as last_success_at,
      obs.last_observation_at,
      obs.last_persisted_at,
      obs.last_event_status,
      coalesce(disp.inserted,0) as records_new,
      coalesce(disp.duplicates,0) as duplicates,
      coalesce(failures.consecutive_failures,0) as consecutive_failures,
      coalesce(cj.active,false) as scheduler_active,
      case
        when lf.collector is null then 'never_run'
        when lf.status <> 'success' then 'acquisition_failure'
        when now() - coalesce(lf.finished_at,lf.started_at) > make_interval(hours => m.acquisition_sla_hours) then 'late'
        else 'updated'
      end as acquisition_state,
      case
        when obs.last_observation_at is null then 'no_data'
        when obs.last_event_status = 'forecast' and obs.last_observation_at > now() then 'forecast_available'
        when now() - obs.last_observation_at > make_interval(hours => m.observation_sla_hours) then 'late'
        else 'updated'
      end as scientific_state
    from source_map m
    left join lateral (
      select f.* from raw.fetch_runs f
      where f.collector=m.collector order by f.started_at desc limit 1
    ) lf on true
    left join lateral (
      select f.finished_at from raw.fetch_runs f
      where f.collector=m.collector and f.status='success'
      order by f.started_at desc limit 1
    ) ls on true
    left join lateral (
      select e.occurred_at as last_observation_at,
             e.created_at as last_persisted_at,
             e.event_status as last_event_status
      from knowledge.events e
      where e.source=m.source_name
      order by e.occurred_at desc nulls last, e.created_at desc
      limit 1
    ) obs on true
    left join lateral (
      select
        count(*) filter (where o.disposition='inserted')::int as inserted,
        count(*) filter (where o.disposition in ('updated','observed_existing'))::int as duplicates
      from provenance.event_run_occurrences o
      where o.run_id=lf.pipeline_run_id and o.collector=m.collector
    ) disp on true
    left join lateral (
      select count(*)::int as consecutive_failures
      from raw.fetch_runs f
      where f.collector=m.collector
        and f.started_at > coalesce((
          select max(s.started_at) from raw.fetch_runs s
          where s.collector=m.collector and s.status='success'
        ), '-infinity'::timestamptz)
        and f.status <> 'success'
    ) failures on true
    left join cron.job cj on cj.jobname = 'sentinela-scientific-' || m.tier
), ranked_events as (
    select e.*,
           row_number() over (
             partition by e.scientific_area
             order by e.created_at desc, e.occurred_at desc nulls last, e.id
           ) as area_rank
    from knowledge.events e
    where e.id <> '3a030303-0000-4000-8000-000000000003'::uuid
), dashboard_events as (
    select r.*,
      sig.priority_level,
      sig.significance_level
    from ranked_events r
    left join lateral (
      select s.priority_level, s.significance_level
      from public.researcher_signals s
      where s.event_id=r.id::text or s.representative_event_id=r.id::text
      order by s.updated_at desc limit 1
    ) sig on true
    where r.area_rank <= 15
), seismic_days as (
    select d.day::date as day,
           count(e.id)::int as events,
           count(e.id) filter (
             where nullif(e.evidence->0->>'magnitude','')::numeric >= 5
           )::int as m5plus,
           exists (
             select 1 from raw.fetch_runs f
             where f.collector='usgs'
               and f.status='success'
               and f.started_at >= d.day
               and f.started_at < d.day + interval '2 days'
           ) as covered
    from generate_series(
      date_trunc('day',now()) - interval '6 days',
      date_trunc('day',now()), interval '1 day'
    ) d(day)
    left join knowledge.events e
      on e.scientific_area='seismology'
     and e.occurred_at >= d.day
     and e.occurred_at < d.day + interval '1 day'
    group by d.day
    order by d.day
), last_runner as (
    select p.* from raw.pipeline_runs p order by p.started_at desc limit 1
), last_dispatch as (
    select r.id, r.status_code, r.timed_out, r.error_msg, r.created
    from net._http_response r
    order by r.created desc limit 1
)
select jsonb_build_object(
  'generated_at', now(),
  'kpis', jsonb_build_object(
    'earthquakes_24h', (select count(*) from knowledge.events where scientific_area='seismology' and event_status='observed_fact' and occurred_at between now()-interval '24 hours' and now()),
    'volcanic_events_24h', (select count(*) from knowledge.events where scientific_area='volcanology' and occurred_at between now()-interval '24 hours' and now()),
    'environmental_events_24h', (select count(*) from knowledge.events where scientific_area='environmental_monitoring' and occurred_at between now()-interval '24 hours' and now()),
    'signals_24h', (select count(*) from public.researcher_signals where created_at >= now()-interval '24 hours'),
    'research_works_24h', (select count(*) from knowledge.research_works where created_at >= now()-interval '24 hours')
  ),
  'seismic_series_7d', (select coalesce(jsonb_agg(jsonb_build_object('day',day,'events',events,'m5plus',m5plus,'covered',covered) order by day),'[]'::jsonb) from seismic_days),
  'events', (select coalesce(jsonb_agg(jsonb_build_object(
      'id',id,'title',title,'summary',summary,'scientific_area',scientific_area,
      'category',category,'source',source,'occurred_at',occurred_at,'created_at',created_at,
      'event_status',event_status,'publication_approved',publication_approved,
      'requires_human_review',requires_human_review,'priority_level',priority_level,
      'significance_level',significance_level,'evidence',evidence
    ) order by created_at desc, occurred_at desc nulls last),'[]'::jsonb) from dashboard_events),
  'collectors', (select coalesce(jsonb_agg(to_jsonb(c) order by c.tier,c.collector),'[]'::jsonb) from collector_health c),
  'tiers', (select coalesce(jsonb_agg(jsonb_build_object('jobid',jobid,'jobname',jobname,'schedule',schedule,'active',active) order by jobid),'[]'::jsonb) from cron.job where jobname like 'sentinela-scientific-%'),
  'lease', (select coalesce(jsonb_agg(jsonb_build_object('lease_name',lease_name,'holder',holder,'acquired_at',acquired_at,'heartbeat_at',heartbeat_at,'expires_at',expires_at,'fencing_token',fencing_token)),'[]'::jsonb) from raw.operational_run_leases),
  'runner', (select jsonb_build_object('run_id',id,'status',status,'started_at',started_at,'completed_at',completed_at,'requested_sources',requested_sources,'successful_sources',successful_sources,'failed_sources',failed_sources,'records_received',records_received,'candidates_generated',candidates_generated,'signals_persisted',signals_persisted,'error_type',error_type) from last_runner),
  'dispatch', (select jsonb_build_object('request_id',id,'status_code',status_code,'timed_out',timed_out,'error',case when error_msg is null then null else left(error_msg,120) end,'created_at',created) from last_dispatch),
  'content', jsonb_build_object(
    'bulletins', (select count(*) from knowledge.bulletins),
    'research_works', (select count(*) from knowledge.research_works),
    'claims', (select count(*) from knowledge.claims),
    'classifications', (select count(*) from knowledge.classifications),
    'researcher_signals', (select count(*) from public.researcher_signals)
  )
);
$$;

revoke all on function public.get_scientific_dashboard_health()
  from public, anon, authenticated;
grant execute on function public.get_scientific_dashboard_health()
  to service_role;

comment on function public.get_scientific_dashboard_health() is
  'Read-only scientific dashboard and operational health projection. It grants no validation, approval or publication authority.';

commit;

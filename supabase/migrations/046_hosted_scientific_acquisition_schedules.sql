-- 046_hosted_scientific_acquisition_schedules.sql
-- Permanent cloud schedules for the four existing operational tiers.

select cron.schedule(
    'sentinela-scientific-urgent',
    '5 * * * *',
    $$select public.dispatch_scientific_acquisition('urgent');$$
);

select cron.schedule(
    'sentinela-scientific-coastal',
    '25 */3 * * *',
    $$select public.dispatch_scientific_acquisition('coastal');$$
);

select cron.schedule(
    'sentinela-scientific-satellite',
    '45 */6 * * *',
    $$select public.dispatch_scientific_acquisition('satellite');$$
);

-- Deliberately offset from coastal 01:25 UTC to avoid needless contention.
select cron.schedule(
    'sentinela-scientific-contextual',
    '35 1 * * *',
    $$select public.dispatch_scientific_acquisition('contextual');$$
);

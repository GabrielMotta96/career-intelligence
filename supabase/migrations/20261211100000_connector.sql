-- ============================================================================
-- Career Intelligence — migration 20261211100000_connector   (PROPOSED)
--
-- NOT APPLIED to any Supabase project. Apply only after the candidate approves, after
-- 20261211090000_ingest_serialization.sql, following supabase/APPLY.md. Tested locally
-- (supabase/tests/connector_test.sql).
--
-- What it adds, for the restricted Cowork connector (Edge Function ci-connector):
--   * ci_state_snapshot(owner): every Career Intelligence row of one owner, read by ONE SQL
--     statement, so it is one consistent database snapshot (no torn reads). Exact numerics
--     are returned as text. For consistent backups and tests (the connector uses ci_ingest_context).
--   * search_preferences gains the approved profile text and versions. ci_get_config(owner)
--     returns the most recently APPROVED row only, and raises when there is none, so
--     production ingestion fails safely instead of using any other configuration.
--     service_role still cannot read the table directly (by design); only this function.
--   * ci_ingest_context(owner, run_key, keys...): the same, restricted to what ONE batch can
--     touch (matching jobs, their links and applications, all sources, the batch's own run).
--     This is what the connector reads, so ingestion cost does not grow with the whole store.
--   * ci_lookup_job(owner, ats_key, canonical_url): the minimum Cowork needs to avoid
--     re-evaluating a known job. No description, notes, salary or application notes.
--   * connector_calls: append-only audit of every connector call (tool, outcome, duration,
--     sizes; never request bodies, tokens or personal data). The owner can read it (RLS).
--     ci_call_begin checks the per-owner, per-tool hourly limit and counts the call in the
--     same transaction; ci_log_call records the outcome. Only these two functions write it.
--   * Every function: set search_path = '', execute for service_role only.
-- Changes no existing data. Rollback: supabase/rollback/20261211100000_connector.down.sql.
-- ============================================================================
begin;

-- ---------------------------------------------------------------- approved config
alter table public.search_preferences
  add column profile_version text,
  add column rubric_version  text,
  add column profile_text    text check (profile_text is null or length(profile_text) <= 60000),
  add column created_at      timestamptz not null default now();

create function public.ci_get_config(p_owner uuid)
returns jsonb
language plpgsql
stable
security definer   -- service_role has no direct access to search_preferences
set search_path = ''
as $$
declare r public.search_preferences;
begin
  select * into r from public.search_preferences
   where owner_id = p_owner and approved_at is not null
   order by approved_at desc, created_at desc
   limit 1;
  if not found then
    raise exception 'no approved configuration for this owner' using errcode = 'P0002';
  end if;
  if r.profile_version is null or r.rubric_version is null then
    raise exception 'the approved configuration is incomplete (profile or rubric version missing)'
      using errcode = 'P0002';
  end if;
  return jsonb_build_object(
    'config_version', r.version, 'profile_version', r.profile_version,
    'rubric_version', r.rubric_version, 'approved_at', r.approved_at,
    'config', r.config, 'profile_text', r.profile_text);
end $$;

-- ---------------------------------------------------------------- consistent snapshot
create function public.ci_state_snapshot(p_owner uuid)
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
  select jsonb_build_object(
    'runs_count', (select count(*) from public.automation_runs where owner_id = p_owner),
    'automation_runs', coalesce((select jsonb_agg(to_jsonb(x) order by x.ingested_at, x.id)
        from public.automation_runs x where x.owner_id = p_owner), '[]'::jsonb),
    'jobs', coalesce((select jsonb_agg(to_jsonb(x) order by x.id)
        from public.jobs x where x.owner_id = p_owner), '[]'::jsonb),
    'sources', coalesce((select jsonb_agg(to_jsonb(x) order by x.name)
        from public.sources x where x.owner_id = p_owner), '[]'::jsonb),
    'evaluations', coalesce((select jsonb_agg(to_jsonb(x) || jsonb_build_object(
          'overall_score', x.overall_score::text, 'reported_score', x.reported_score::text,
          'pay_monthly_usd_min', x.pay_monthly_usd_min::text,
          'pay_monthly_usd_max', x.pay_monthly_usd_max::text) order by x.seq)
        from public.evaluations x where x.owner_id = p_owner), '[]'::jsonb),
    'source_checks', coalesce((select jsonb_agg(to_jsonb(x) order by x.checked_at, x.id)
        from public.source_checks x where x.owner_id = p_owner), '[]'::jsonb),
    'job_sources', coalesce((select jsonb_agg(to_jsonb(x)
          order by x.discovered_at, x.job_id, x.source_id, x.listing_url)
        from public.job_sources x where x.owner_id = p_owner), '[]'::jsonb),
    'applications', coalesce((select jsonb_agg(to_jsonb(x) order by x.job_id)
        from public.applications x where x.owner_id = p_owner), '[]'::jsonb),
    'application_stage_history', coalesce((select jsonb_agg(to_jsonb(x) order by x.changed_at, x.id)
        from public.application_stage_history x where x.owner_id = p_owner), '[]'::jsonb),
    'quarantine', coalesce((select jsonb_agg(to_jsonb(x) || jsonb_build_object(
          'server_score', x.server_score::text) order by x.created_at, x.id)
        from public.quarantine x where x.owner_id = p_owner), '[]'::jsonb),
    'ingestion_audit', coalesce((select jsonb_agg(to_jsonb(x) order by x.id)
        from public.ingestion_audit x where x.owner_id = p_owner), '[]'::jsonb))
$$;

-- ---------------------------------------------------------------- ingestion context
-- What one batch can touch, instead of the whole store (the Edge Function has 2 s of CPU):
-- the jobs whose ATS key, canonical URL or fuzzy key matches a key of the batch, with their
-- links, applications and stage history; every source (a short list); the batch's own run if
-- it was already imported (replays); and the runs those links refer to. One SQL statement, so
-- one consistent snapshot; runs_count is the stale-state base that ingest_apply re-checks.
-- Same shape and order as ci_state_snapshot, so the engine loads it the same way.
create function public.ci_ingest_context(p_owner uuid, p_run_key text, p_ats_keys text[],
                                         p_urls text[], p_fuzzy_keys text[])
returns jsonb
language plpgsql
stable
security invoker
set search_path = ''
as $$
begin
  if p_run_key is null or coalesce(cardinality(p_ats_keys), 0) > 100
     or coalesce(cardinality(p_urls), 0) > 100 or coalesce(cardinality(p_fuzzy_keys), 0) > 100 then
    raise exception 'ci_ingest_context: run key missing or too many keys' using errcode = '22023';
  end if;
  return (
  with m as (
    select j.id from public.jobs j
     where j.owner_id = p_owner
       and (j.ats_key = any (coalesce(p_ats_keys, '{}')) or j.canonical_url = any (coalesce(p_urls, '{}'))
            or j.fuzzy_key = any (coalesce(p_fuzzy_keys, '{}')))),
  this_run as (
    select r.id from public.automation_runs r where r.owner_id = p_owner and r.run_key = p_run_key),
  links as (
    select x.* from public.job_sources x where x.owner_id = p_owner and x.job_id in (select id from m)),
  runs as (
    select r.* from public.automation_runs r
     where r.owner_id = p_owner
       and (r.id in (select id from this_run) or r.id in (select run_id from links)))
  select jsonb_build_object(
    'runs_count', (select count(*) from public.automation_runs where owner_id = p_owner),
    'automation_runs', coalesce((select jsonb_agg(to_jsonb(x) order by x.ingested_at, x.id) from runs x), '[]'::jsonb),
    'jobs', coalesce((select jsonb_agg(to_jsonb(x) order by x.id)
        from public.jobs x where x.owner_id = p_owner and x.id in (select id from m)), '[]'::jsonb),
    'sources', coalesce((select jsonb_agg(to_jsonb(x) order by x.name)
        from public.sources x where x.owner_id = p_owner), '[]'::jsonb),
    'evaluations', coalesce((select jsonb_agg(jsonb_build_object('id', x.id, 'job_id', x.job_id,
          'run_id', x.run_id, 'seq', x.seq) order by x.seq)
        from public.evaluations x where x.owner_id = p_owner and x.run_id in (select id from this_run)), '[]'::jsonb),
    'source_checks', '[]'::jsonb,
    'job_sources', coalesce((select jsonb_agg(to_jsonb(x)
          order by x.discovered_at, x.job_id, x.source_id, x.listing_url) from links x), '[]'::jsonb),
    'applications', coalesce((select jsonb_agg(to_jsonb(x) order by x.job_id)
        from public.applications x where x.owner_id = p_owner and x.job_id in (select id from m)), '[]'::jsonb),
    'application_stage_history', coalesce((select jsonb_agg(to_jsonb(x) order by x.changed_at, x.id)
        from public.application_stage_history x
       where x.owner_id = p_owner and x.job_id in (select id from m)), '[]'::jsonb),
    'quarantine', '[]'::jsonb,
    'ingestion_audit', '[]'::jsonb));
end $$;

-- ---------------------------------------------------------------- lookup
create function public.ci_lookup_job(p_owner uuid, p_ats_key text, p_canonical_url text)
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
  -- Exactly the job ingestion would merge into (Repository.find_job, jobs in id order): the
  -- ATS key first; else the same canonical URL, unless that job has a DIFFERENT ATS key
  -- (another requisition on a shared careers page).
  with c as (
    select x.*, 0 as rank_ from public.jobs x
     where x.owner_id = p_owner and p_ats_key is not null and x.ats_key = p_ats_key
    union all
    select x.*, 1 from public.jobs x
     where x.owner_id = p_owner and x.canonical_url = p_canonical_url
       and (p_ats_key is null or x.ats_key is null or x.ats_key = p_ats_key)),
  j as (select * from c order by rank_, id limit 1),
  e as (
    select ev.decision, ev.overall_score, ev.evaluated_at from public.evaluations ev, j
     where ev.owner_id = p_owner and ev.job_id = j.id
       and not (ev.server_overrides @> '["older_sighting"]'::jsonb)
     order by ev.seq desc limit 1)
  select case when not exists (select 1 from j) then jsonb_build_object('found', false)
  else (select jsonb_build_object(
      'found', true, 'title', left(j.title, 200), 'company', left(j.company, 200), 'availability', j.availability,
      'first_seen_at', j.first_seen_at, 'last_seen_at', j.last_seen_at,
      'latest_decision', e.decision, 'latest_score', e.overall_score::text,
      'latest_evaluated_at', e.evaluated_at,
      'stage', (select a.stage from public.applications a
                 where a.owner_id = p_owner and a.job_id = j.id))
    from j left join e on true) end
$$;

-- ---------------------------------------------------------------- connector audit + limits
create table public.connector_calls (
  id          bigint generated always as identity primary key,
  owner_id    uuid not null references auth.users(id),
  tool        text not null check (tool in ('get_config','lookup_job','ingest_batch','auth','protocol')),
  outcome     text not null check (outcome in
                ('started','ok','invalid','denied','rate_limited','too_large','stale','unavailable','error')),
  request_id  text not null check (length(request_id) <= 64),
  duration_ms integer not null check (duration_ms >= 0),
  bytes_in    integer not null default 0 check (bytes_in >= 0),
  detail      jsonb not null default '{}'::jsonb check (length(detail::text) <= 4000),
  created_at  timestamptz not null default now()
);
create index connector_calls_owner on public.connector_calls (owner_id, tool, created_at desc);
create trigger connector_calls_immutable before update or delete on public.connector_calls
  for each row execute function public.forbid_change();
alter table public.connector_calls enable row level security;
revoke all on public.connector_calls from anon, authenticated, service_role;
grant select on public.connector_calls to authenticated;
create policy owner_read on public.connector_calls for select to authenticated
  using (owner_id = (select auth.uid()));
-- service_role may read the log (backups) but never write it directly: rows are written only
-- through the two functions below (security definer), so a code or dependency bug in the
-- Edge Function cannot forge or bulk-insert audit rows with arbitrary content.
grant select on public.connector_calls to service_role;

-- Rate limit: check AND count in the same transaction, under a per-owner, per-tool lock, so
-- concurrent calls cannot all pass (the 'started' row is written before the lock is released).
-- Only 'started' rows count. A refused call writes one 'rate_limited' row per minute at most.
create function public.ci_call_begin(p_owner uuid, p_tool text, p_limit integer, p_request_id text,
                                     p_bytes_in integer)
returns boolean
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare n integer;
begin
  if p_limit is null or p_limit < 1 then
    raise exception 'ci_call_begin: limit must be positive' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('career-intelligence:rate:' || p_owner::text || ':' || p_tool, 0));
  select count(*) into n from public.connector_calls
   where owner_id = p_owner and tool = p_tool and outcome = 'started'
     and created_at > now() - interval '1 hour';
  if n >= p_limit then
    if not exists (select 1 from public.connector_calls
                    where owner_id = p_owner and tool = p_tool and outcome = 'rate_limited'
                      and created_at > now() - interval '1 minute') then
      insert into public.connector_calls (owner_id, tool, outcome, request_id, duration_ms, bytes_in)
      values (p_owner, p_tool, 'rate_limited', left(p_request_id, 64), 0, greatest(coalesce(p_bytes_in, 0), 0));
    end if;
    return false;
  end if;
  insert into public.connector_calls (owner_id, tool, outcome, request_id, duration_ms, bytes_in)
  values (p_owner, p_tool, 'started', left(p_request_id, 64), 0, greatest(coalesce(p_bytes_in, 0), 0));
  return true;
end $$;

-- The outcome of a call that was started (or an authentication / protocol event).
create function public.ci_log_call(p_owner uuid, p_tool text, p_outcome text, p_request_id text,
                                   p_duration_ms integer, p_bytes_in integer, p_detail jsonb)
returns void
language plpgsql
volatile
security definer
set search_path = ''
as $$
begin
  if p_outcome in ('started', 'rate_limited') then
    raise exception 'ci_log_call: outcome reserved for ci_call_begin' using errcode = '22023';
  end if;
  insert into public.connector_calls (owner_id, tool, outcome, request_id, duration_ms, bytes_in, detail)
  values (p_owner, p_tool, p_outcome, left(p_request_id, 64), greatest(p_duration_ms, 0),
          greatest(coalesce(p_bytes_in, 0), 0), coalesce(p_detail, '{}'::jsonb));
end $$;

-- ---------------------------------------------------------------- grants
do $$
declare f text;
begin
  foreach f in array array[
    'public.ci_get_config(uuid)', 'public.ci_state_snapshot(uuid)',
    'public.ci_ingest_context(uuid, text, text[], text[], text[])',
    'public.ci_lookup_job(uuid, text, text)', 'public.ci_call_begin(uuid, text, integer, text, integer)',
    'public.ci_log_call(uuid, text, text, text, integer, integer, jsonb)'] loop
    execute format('revoke execute on function %s from public, anon, authenticated', f);
    execute format('grant execute on function %s to service_role', f);
  end loop;
end $$;

commit;

-- ============================================================================
-- Career Intelligence — migration 20261210180000_ingest_functions
--
-- Adds two functions. Creates no tables, changes no existing rows, contains no data
-- and no secrets. Apply after 20261210120000_init.sql, following supabase/APPLY.md.
--
-- 1. public.ingest_apply(p_owner, p_payload)
--      Writes ONE batch that the Python engine has already validated, re-scored and
--      deduplicated, in a single transaction: either every row of the batch is saved
--      or none is. Executable ONLY by service_role (the secret key), which is used only
--      by scripts/import_batch.py on the owner's computer. Never by the dashboard.
-- 2. public.set_application_stage(p_job_id, p_stage, p_notes)
--      The dashboard's stage change and its history entry in one transaction, run AS
--      the signed-in user (security invoker): RLS and column grants still apply.
-- ============================================================================
begin;

-- ---------------------------------------------------------------- small helpers
-- JSON array -> text[]; anything that is not an array (absent, null) -> empty array.
create or replace function public.jsonb_text_array(j jsonb) returns text[]
language sql immutable
set search_path = ''
as $$
  select case when jsonb_typeof(j) = 'array'
              then array(select jsonb_array_elements_text(j))
              else '{}'::text[] end
$$;

-- JSON null and SQL null both become SQL null.
create or replace function public.jsonb_or_null(j jsonb) returns jsonb
language sql immutable
set search_path = ''
as $$
  select case when j is null or j = 'null'::jsonb then null else j end
$$;

-- ---------------------------------------------------------------- 1. batch writer
create or replace function public.ingest_apply(p_owner uuid, p_payload jsonb)
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_run    uuid;
  v_source uuid;
  v_count  integer;
  r        jsonb;
  e        jsonb;
begin
  if p_owner is null then
    raise exception 'ingest_apply: owner is required' using errcode = '22004';
  end if;
  if jsonb_typeof(p_payload) is distinct from 'object' then
    raise exception 'ingest_apply: payload must be a JSON object' using errcode = '22023';
  end if;

  -- The run row first: everything else in the batch references it.
  r := public.jsonb_or_null(p_payload -> 'run');
  if r is not null then
    insert into public.automation_runs (
      owner_id, run_key, fingerprint, schema_version, profile_version, rubric_version,
      started_at, finished_at, status, discovered_count, accepted, new_jobs, duplicates,
      rejected, quarantined, agent_errors, item_errors)
    values (
      p_owner, r ->> 'run_key', r ->> 'fingerprint', r ->> 'schema_version',
      r ->> 'profile_version', r ->> 'rubric_version',
      (r ->> 'started_at')::timestamptz, (r ->> 'finished_at')::timestamptz, r ->> 'status',
      (r ->> 'discovered_count')::integer, (r ->> 'accepted')::integer,
      (r ->> 'new_jobs')::integer, (r ->> 'duplicates')::integer,
      (r ->> 'rejected')::integer, (r ->> 'quarantined')::integer,
      coalesce(public.jsonb_or_null(r -> 'agent_errors'), '[]'::jsonb),
      coalesce(public.jsonb_or_null(r -> 'item_errors'), '[]'::jsonb))
    returning id into v_run;
  end if;

  if v_run is null and (
       jsonb_array_length(coalesce(p_payload -> 'evaluations', '[]')) > 0
    or jsonb_array_length(coalesce(p_payload -> 'job_sources', '[]')) > 0
    or jsonb_array_length(coalesce(p_payload -> 'source_checks', '[]')) > 0
    or jsonb_array_length(coalesce(p_payload -> 'quarantine', '[]')) > 0) then
    raise exception 'ingest_apply: batch rows require a run' using errcode = '22023';
  end if;

  -- Sources registry (upsert by name; timestamps only move forward).
  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'sources', '[]')) loop
    insert into public.sources as s
      (owner_id, name, source_type, home_url, last_checked_at, last_success_at)
    values (p_owner, e ->> 'name', e ->> 'source_type', e ->> 'home_url',
            (e ->> 'last_checked_at')::timestamptz, (e ->> 'last_success_at')::timestamptz)
    on conflict (owner_id, name) do update set
      source_type     = coalesce(excluded.source_type, s.source_type),
      home_url        = coalesce(excluded.home_url, s.home_url),
      last_checked_at = greatest(excluded.last_checked_at, s.last_checked_at),
      last_success_at = greatest(excluded.last_success_at, s.last_success_at);
  end loop;

  -- Jobs (insert or update by the engine's stable id). favorite and first_seen_at are
  -- never changed by ingestion; last_seen_at never moves backwards.
  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'jobs', '[]')) loop
    insert into public.jobs as j (
      id, owner_id, canonical_url, original_url, ats_provider, ats_id, ats_key, company,
      company_norm, fuzzy_key, title, recruiter, location, remote_scope, timezone_requirement,
      employment_type, engagement_type, seniority, seniority_level, employer_hq_country,
      employer_region, domestic_only, area, description, required_languages, published_date,
      availability, availability_evidence, expired_at, first_seen_at, last_seen_at,
      possible_duplicate_of)
    values (
      (e ->> 'id')::uuid, p_owner, e ->> 'canonical_url', e ->> 'original_url',
      e ->> 'ats_provider', e ->> 'ats_id', e ->> 'ats_key', e ->> 'company',
      e ->> 'company_norm', e ->> 'fuzzy_key', e ->> 'title', e ->> 'recruiter',
      e ->> 'location', public.jsonb_or_null(e -> 'remote_scope'), e ->> 'timezone_requirement',
      e ->> 'employment_type', e ->> 'engagement_type', e ->> 'seniority',
      e ->> 'seniority_level', e ->> 'employer_hq_country', e ->> 'employer_region',
      (e ->> 'domestic_only')::boolean, e ->> 'area', e ->> 'description',
      public.jsonb_text_array(e -> 'required_languages'), (e ->> 'published_date')::date,
      coalesce(e ->> 'availability', 'unknown'), e ->> 'availability_evidence',
      (e ->> 'expired_at')::timestamptz, (e ->> 'first_seen_at')::timestamptz,
      (e ->> 'last_seen_at')::timestamptz,
      public.jsonb_text_array(e -> 'possible_duplicate_of')::uuid[])
    on conflict (id) do update set
      canonical_url         = excluded.canonical_url,
      original_url          = excluded.original_url,
      ats_provider          = excluded.ats_provider,
      ats_id                = excluded.ats_id,
      ats_key               = excluded.ats_key,
      company               = excluded.company,
      company_norm          = excluded.company_norm,
      fuzzy_key             = excluded.fuzzy_key,
      title                 = excluded.title,
      recruiter             = excluded.recruiter,
      location              = excluded.location,
      remote_scope          = excluded.remote_scope,
      timezone_requirement  = excluded.timezone_requirement,
      employment_type       = excluded.employment_type,
      engagement_type       = excluded.engagement_type,
      seniority             = excluded.seniority,
      seniority_level       = excluded.seniority_level,
      employer_hq_country   = excluded.employer_hq_country,
      employer_region       = excluded.employer_region,
      domestic_only         = excluded.domestic_only,
      area                  = excluded.area,
      description           = excluded.description,
      required_languages    = excluded.required_languages,
      published_date        = excluded.published_date,
      availability          = excluded.availability,
      availability_evidence = excluded.availability_evidence,
      expired_at            = excluded.expired_at,
      last_seen_at          = greatest(excluded.last_seen_at, j.last_seen_at)
    where j.owner_id = p_owner;
    get diagnostics v_count = row_count;
    if v_count = 0 then  -- the id belongs to someone else: never touch it
      raise exception 'ingest_apply: job id conflict' using errcode = '23505';
    end if;
  end loop;

  -- Evaluations, append-only, in payload order (seq = ingestion order).
  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'evaluations', '[]')) loop
    insert into public.evaluations (
      owner_id, job_id, run_id, profile_version, rubric_version, config_version,
      overall_score, reported_score, decision, reported_decision, reasons, server_overrides,
      gates, gate_status, scores, unknown_dimensions, not_applicable_dimensions, salary,
      pay_status, pay_monthly_usd_min, pay_monthly_usd_max, gaps, rationale, evaluated_at)
    values (
      p_owner, (e ->> 'job_id')::uuid, v_run, e ->> 'profile_version', e ->> 'rubric_version',
      e ->> 'config_version', (e ->> 'overall_score')::numeric, (e ->> 'reported_score')::numeric,
      e ->> 'decision', e ->> 'reported_decision',
      coalesce(public.jsonb_or_null(e -> 'reasons'), '[]'::jsonb),
      coalesce(public.jsonb_or_null(e -> 'server_overrides'), '[]'::jsonb),
      e -> 'gates', e -> 'gate_status', e -> 'scores',
      public.jsonb_text_array(e -> 'unknown_dimensions'),
      public.jsonb_text_array(e -> 'not_applicable_dimensions'),
      e -> 'salary', e ->> 'pay_status',
      (e ->> 'pay_monthly_usd_min')::numeric, (e ->> 'pay_monthly_usd_max')::numeric,
      coalesce(public.jsonb_or_null(e -> 'gaps'), '[]'::jsonb), e ->> 'rationale',
      (e ->> 'evaluated_at')::timestamptz);
  end loop;

  -- Where each job was seen.
  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'job_sources', '[]')) loop
    select id into v_source from public.sources
     where owner_id = p_owner and name = e ->> 'source_name';
    if v_source is null then
      raise exception 'ingest_apply: unknown source' using errcode = '23503';
    end if;
    insert into public.job_sources (owner_id, job_id, source_id, listing_url, run_id, discovered_at)
    values (p_owner, (e ->> 'job_id')::uuid, v_source, e ->> 'listing_url', v_run,
            (e ->> 'discovered_at')::timestamptz)
    on conflict do nothing;
  end loop;

  -- Per-source check results for this run.
  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'source_checks', '[]')) loop
    select id into v_source from public.sources
     where owner_id = p_owner and name = e ->> 'source_name';
    if v_source is null then
      raise exception 'ingest_apply: unknown source' using errcode = '23503';
    end if;
    insert into public.source_checks (owner_id, source_id, run_id, status, note, checked_at)
    values (p_owner, v_source, v_run, e ->> 'status', e ->> 'note', (e ->> 'checked_at')::timestamptz);
  end loop;

  -- Application rows. Ingestion only creates them or archives them, and NEVER
  -- changes a stage the owner set by hand (stage_set_manually).
  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'applications', '[]')) loop
    if (e ->> 'is_new')::boolean then
      insert into public.applications (owner_id, job_id, stage)
      values (p_owner, (e ->> 'job_id')::uuid, e ->> 'stage')
      on conflict (owner_id, job_id) do nothing;
    else
      update public.applications
         set stage = e ->> 'stage'
       where owner_id = p_owner and job_id = (e ->> 'job_id')::uuid
         and not stage_set_manually and stage <> e ->> 'stage';
    end if;
    get diagnostics v_count = row_count;
    if v_count > 0 then
      insert into public.application_stage_history (owner_id, job_id, stage, changed_by)
      select p_owner, (e ->> 'job_id')::uuid, h ->> 'stage', 'system'
        from jsonb_array_elements(coalesce(e -> 'history', '[]')) as h;
    end if;
  end loop;

  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'quarantine', '[]')) loop
    insert into public.quarantine (owner_id, run_id, item, reasons, server_decision, server_score)
    values (p_owner, v_run, e -> 'item', coalesce(public.jsonb_or_null(e -> 'reasons'), '[]'::jsonb),
            e ->> 'server_decision', (e ->> 'server_score')::numeric);
  end loop;

  for e in select value from jsonb_array_elements(coalesce(p_payload -> 'audit', '[]')) loop
    insert into public.ingestion_audit (owner_id, run_key, outcome, detail)
    values (p_owner, e ->> 'run_key', e ->> 'outcome',
            coalesce(public.jsonb_or_null(e -> 'detail'), '{}'::jsonb));
  end loop;

  return jsonb_build_object(
    'run_id', v_run,
    'jobs', jsonb_array_length(coalesce(p_payload -> 'jobs', '[]')),
    'evaluations', jsonb_array_length(coalesce(p_payload -> 'evaluations', '[]')),
    'quarantine', jsonb_array_length(coalesce(p_payload -> 'quarantine', '[]')));
end $$;

-- ---------------------------------------------------------------- 2. dashboard stage change
create or replace function public.set_application_stage(
  p_job_id uuid, p_stage text, p_notes text default null)
returns void
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_owner uuid := (select auth.uid());
  v_stage text;
begin
  if v_owner is null then
    raise exception 'not signed in' using errcode = '28000';
  end if;
  if p_stage is null or p_stage not in
       ('New','Saved','Applied','Interview','Offer','Rejected','Archived') then
    raise exception 'unknown stage' using errcode = '22023';
  end if;

  select stage into v_stage from public.applications
   where owner_id = v_owner and job_id = p_job_id;
  if not found then
    if not exists (select 1 from public.jobs where owner_id = v_owner and id = p_job_id) then
      raise exception 'job not found' using errcode = 'P0002';
    end if;
    insert into public.applications (owner_id, job_id, stage) values (v_owner, p_job_id, 'New');
    v_stage := 'New';
  end if;

  if v_stage <> p_stage then  -- only a real stage change locks the stage as manual
    update public.applications
       set stage = p_stage,
           stage_set_manually = true,
           applied_at = case when p_stage = 'Applied' and applied_at is null
                             then now() else applied_at end,
           notes = coalesce(p_notes, notes)
     where owner_id = v_owner and job_id = p_job_id;
    insert into public.application_stage_history (owner_id, job_id, stage, changed_by)
    values (v_owner, p_job_id, p_stage, 'user');
  elsif p_notes is not null then
    update public.applications set notes = p_notes
     where owner_id = v_owner and job_id = p_job_id;
  end if;
end $$;

-- ---------------------------------------------------------------- privileges
-- New functions are executable by everyone by default; lock them down explicitly.
revoke execute on function public.jsonb_text_array(jsonb) from public, anon, authenticated;
revoke execute on function public.jsonb_or_null(jsonb) from public, anon, authenticated;
grant  execute on function public.jsonb_text_array(jsonb) to service_role;
grant  execute on function public.jsonb_or_null(jsonb) to service_role;
revoke execute on function public.ingest_apply(uuid, jsonb) from public, anon, authenticated;
grant  execute on function public.ingest_apply(uuid, jsonb) to service_role;
revoke execute on function public.set_application_stage(uuid, text, text) from public, anon;
grant  execute on function public.set_application_stage(uuid, text, text) to authenticated;

commit;

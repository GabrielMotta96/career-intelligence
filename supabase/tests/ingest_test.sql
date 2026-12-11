-- ============================================================================
-- Career Intelligence — ingestion & stage-change test (run in the Supabase SQL Editor)
--
-- Run AFTER migrations 20261210180000_ingest_functions.sql,
-- 20261210190000_service_role_grants.sql and 20261210200000_service_role_least_privilege.sql,
-- on the DEVELOPMENT project.
-- One DO block: it creates two throwaway users with fake rows, checks the rules of
-- ingest_apply and set_application_stage, then ALWAYS raises an error at the end so that
-- Postgres rolls back everything it created. Nothing persists.
--
-- Expected final message:
--   ERROR: ALL 16 INGEST TESTS PASSED - this error is expected; it rolls back all test data.
-- Any other message starting with "FAIL" names the rule that is broken.
-- ============================================================================
do $$
declare
  ua    uuid := gen_random_uuid();   -- test user A (owner)
  ub    uuid := gen_random_uuid();   -- test user B
  ja    uuid := gen_random_uuid();   -- A's job
  n     bigint;
  s     text;
  b     boolean;
  ts    timestamptz;
  ok    int := 0;
  gates jsonb := '{"geography":"pass","language":"pass","authorization":"pass",
                   "attendance":"pass","mandatory_qualifications":"pass"}';
  job   jsonb;
  ev    jsonb;
  run1  jsonb;
begin
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password,
                          email_confirmed_at, created_at, updated_at,
                          raw_app_meta_data, raw_user_meta_data)
  values ('00000000-0000-0000-0000-000000000000', ua, 'authenticated', 'authenticated',
          'ingest-test-a@example.invalid', '', now(), now(), now(), '{}', '{}'),
         ('00000000-0000-0000-0000-000000000000', ub, 'authenticated', 'authenticated',
          'ingest-test-b@example.invalid', '', now(), now(), now(), '{}', '{}');

  job := jsonb_build_object(
    'id', ja, 'canonical_url', 'https://jobs.example.com/1', 'original_url', 'https://jobs.example.com/1',
    'ats_provider', 'greenhouse', 'ats_id', '1', 'ats_key', 'greenhouse|1|acme', 'company', 'Acme',
    'company_norm', 'acme', 'fuzzy_key', 'acme|head of seo|remote', 'title', 'Head of SEO',
    'required_languages', '["en"]'::jsonb, 'remote_scope', '{"type":"worldwide"}'::jsonb,
    'availability', 'active', 'first_seen_at', '2026-12-01T00:00:00Z',
    'last_seen_at', '2026-12-05T00:00:00Z', 'possible_duplicate_of', '[]'::jsonb);
  ev := jsonb_build_object(
    'job_id', ja, 'profile_version', 'p', 'rubric_version', 'r', 'config_version', 'c',
    'overall_score', '95.5', 'reported_score', 95.5, 'decision', 'qualified',
    'reported_decision', 'qualified', 'reasons', '[]'::jsonb, 'gates', gates,
    'gate_status', gates, 'scores', '{}'::jsonb, 'salary', '{}'::jsonb, 'pay_status', 'meets',
    'gaps', '[]'::jsonb, 'rationale', 'test', 'evaluated_at', '2026-12-05T00:00:00Z');
  run1 := jsonb_build_object(
    'run_key', 'it-run-1', 'fingerprint', 'f1', 'schema_version', '1.1', 'profile_version', 'p',
    'rubric_version', 'r', 'started_at', '2026-12-05T00:00:00Z', 'finished_at', '2026-12-05T00:10:00Z',
    'status', 'success', 'discovered_count', 1, 'accepted', 1, 'new_jobs', 1, 'duplicates', 0,
    'rejected', 0, 'quarantined', 1, 'agent_errors', '[]'::jsonb, 'item_errors', '[]'::jsonb);

  -- I0 the secret key's role has exactly the privileges the import needs: read access plus
  -- either direct write grants (migrations 3-6) or, after migration 7, only the import
  -- function, which then writes with its owner's rights (security definer).
  if not (has_table_privilege('service_role', 'public.jobs', 'SELECT')
          and has_function_privilege('service_role', 'public.ingest_apply(uuid, jsonb)', 'EXECUTE')
          and ((has_table_privilege('service_role', 'public.automation_runs', 'INSERT')
                and has_table_privilege('service_role', 'public.jobs', 'UPDATE')
                and has_table_privilege('service_role', 'public.evaluations', 'INSERT')
                and has_table_privilege('service_role', 'public.ingestion_audit', 'INSERT'))
               or (select prosecdef from pg_proc where oid = 'public.ingest_apply(uuid, jsonb)'::regprocedure))) then
    raise exception 'FAIL I0: service_role is missing privileges - apply 20261210190000_service_role_grants.sql'
      using errcode = 'P0003';
  end if;
  select string_agg(t || ':' || p, ', ') into s
    from unnest(array['automation_runs','jobs','evaluations','sources','source_checks',
                      'job_sources','applications','application_stage_history','quarantine',
                      'ingestion_audit','search_preferences']) as t
   cross join unnest(array['DELETE','TRUNCATE','REFERENCES','TRIGGER']) as p
   where has_table_privilege('service_role', 'public.' || t, p);
  if s is not null or has_table_privilege('service_role', 'public.evaluations', 'UPDATE') then
    raise exception 'FAIL I0: service_role has more privileges than the import needs (%) - apply 20261210200000_service_role_least_privilege.sql',
      coalesce(s, 'evaluations:UPDATE') using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- ------------------------------------------------------------ as the import script
  execute 'set local role service_role';

  -- I1 a complete batch is saved
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ua), 
    'run', run1,
    'sources', jsonb_build_array(jsonb_build_object('name', 'Board', 'source_type', 'board',
               'home_url', 'https://board.example.org', 'last_checked_at', '2026-12-05T00:10:00Z',
               'last_success_at', '2026-12-05T00:10:00Z')),
    'jobs', jsonb_build_array(job),
    'evaluations', jsonb_build_array(ev),
    'job_sources', jsonb_build_array(jsonb_build_object('job_id', ja, 'source_name', 'Board',
                   'listing_url', 'https://board.example.org/1', 'discovered_at', '2026-12-05T00:00:00Z')),
    'source_checks', jsonb_build_array(jsonb_build_object('source_name', 'Board', 'status', 'success',
                     'note', null, 'checked_at', '2026-12-05T00:10:00Z')),
    'applications', jsonb_build_array(jsonb_build_object('job_id', ja, 'stage', 'New', 'is_new', true,
                    'history', '[{"stage":"New"}]'::jsonb)),
    'quarantine', jsonb_build_array(jsonb_build_object('item', '{"title":"x"}'::jsonb,
                  'reasons', '["conflict"]'::jsonb, 'server_decision', 'review', 'server_score', '80')),
    'audit', jsonb_build_array(jsonb_build_object('run_key', 'it-run-1', 'outcome', 'success',
             'detail', '{"accepted":1}'::jsonb))));
  select (select count(*) from public.automation_runs where owner_id = ua)
       + (select count(*) from public.jobs where owner_id = ua)
       + (select count(*) from public.evaluations where owner_id = ua)
       + (select count(*) from public.job_sources where owner_id = ua)
       + (select count(*) from public.source_checks where owner_id = ua)
       + (select count(*) from public.applications where owner_id = ua)
       + (select count(*) from public.application_stage_history where owner_id = ua)
       + (select count(*) from public.quarantine where owner_id = ua)
       + (select count(*) from public.ingestion_audit where owner_id = ua) into n;
  if n <> 9 then raise exception 'FAIL I1: expected 9 rows, got %', n using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- I2 one invalid row -> the WHOLE batch is refused (no run, no job saved)
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ua), 
      'run', run1 || '{"run_key":"it-run-2","fingerprint":"f2"}',
      'jobs', jsonb_build_array(job || jsonb_build_object('id', gen_random_uuid(),
              'ats_key', 'greenhouse|2|acme', 'canonical_url', 'https://jobs.example.com/2')),
      'evaluations', jsonb_build_array(ev || '{"overall_score":"50"}')));
    raise exception 'FAIL I2: invalid qualified evaluation accepted' using errcode = 'P0003';
  exception when check_violation then
    if exists (select 1 from public.automation_runs where owner_id = ua and run_key = 'it-run-2')
       or (select count(*) from public.jobs where owner_id = ua) <> 1 then
      raise exception 'FAIL I2: part of a refused batch was saved' using errcode = 'P0003';
    end if;
    ok := ok + 1;
  end;

  -- I3 the same run_key twice is refused
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ua), 'run', run1));
    raise exception 'FAIL I3: duplicate run_key accepted' using errcode = 'P0003';
  exception when unique_violation then ok := ok + 1;
  end;

  -- I4 batch rows without a run are refused
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ua), 'evaluations', jsonb_build_array(ev)));
    raise exception 'FAIL I4: evaluation without a run accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then ok := ok + 1;
  end;

  -- I5 a stage the owner chose by hand is never changed by ingestion
  execute 'reset role';
  update public.applications set stage = 'Applied', stage_set_manually = true
   where owner_id = ua and job_id = ja;
  execute 'set local role service_role';
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ua), 'applications', jsonb_build_array(
    jsonb_build_object('job_id', ja, 'stage', 'Archived', 'is_new', false,
                       'history', '[{"stage":"Archived"}]'::jsonb))));
  select stage into s from public.applications where owner_id = ua and job_id = ja;
  select count(*) into n from public.application_stage_history where owner_id = ua and job_id = ja;
  if s <> 'Applied' or n <> 1 then
    raise exception 'FAIL I5: manual stage overwritten (stage %, history %)', s, n using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- I6 a stage NOT chosen by hand is archived, with a system history row
  execute 'reset role';
  update public.applications set stage = 'New', stage_set_manually = false
   where owner_id = ua and job_id = ja;
  execute 'set local role service_role';
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ua), 'applications', jsonb_build_array(
    jsonb_build_object('job_id', ja, 'stage', 'Archived', 'is_new', false,
                       'history', '[{"stage":"Archived"}]'::jsonb))));
  select stage into s from public.applications where owner_id = ua and job_id = ja;
  select count(*) into n from public.application_stage_history
   where owner_id = ua and job_id = ja and changed_by = 'system' and stage = 'Archived';
  if s <> 'Archived' or n <> 1 then
    raise exception 'FAIL I6: automatic archive not applied' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- I7 re-ingesting a job keeps the favorite and never moves last_seen_at backwards
  execute 'reset role';
  update public.jobs set favorite = true where id = ja;
  execute 'set local role service_role';
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ua), 'jobs', jsonb_build_array(
    job || '{"last_seen_at":"2026-12-02T00:00:00Z","title":"Head of SEO (updated)"}')));
  select favorite, last_seen_at, title = 'Head of SEO (updated)' into b, ts, s
    from public.jobs where id = ja;
  if not b or ts <> '2026-12-05T00:00:00Z'::timestamptz or s <> 'true' then
    raise exception 'FAIL I7: favorite or last_seen_at changed by ingestion' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- I8 a job id that belongs to another owner is never touched
  begin
    perform public.ingest_apply(ub, jsonb_build_object('base_runs', (select count(*) from public.automation_runs where owner_id = ub), 'jobs', jsonb_build_array(job)));
    raise exception 'FAIL I8: another owner''s job id accepted' using errcode = 'P0003';
  exception when unique_violation then ok := ok + 1;
  end;

  -- ------------------------------------------------------------ as user A (dashboard)
  execute 'reset role';
  execute 'set local role authenticated';
  perform set_config('request.jwt.claims', json_build_object('sub', ua, 'role', 'authenticated')::text, true);

  -- I9 the dashboard cannot call the batch writer
  begin
    perform public.ingest_apply(ua, '{}'::jsonb);
    raise exception 'FAIL I9: dashboard user called ingest_apply' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- I10 A changes the stage of A's job: saved, locked as manual, history by "user"
  perform public.set_application_stage(ja, 'Interview', 'first call booked');
  select count(*) into n from public.applications
   where owner_id = ua and job_id = ja and stage = 'Interview' and stage_set_manually
     and notes = 'first call booked';
  if n <> 1 or not exists (select 1 from public.application_stage_history
                           where job_id = ja and stage = 'Interview' and changed_by = 'user') then
    raise exception 'FAIL I10: stage change not saved correctly' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- I11 notes-only change: notes saved, no extra history row
  select count(*) into n from public.application_stage_history where job_id = ja;
  perform public.set_application_stage(ja, 'Interview', 'second call');
  if (select count(*) from public.application_stage_history where job_id = ja) <> n
     or (select notes from public.applications where job_id = ja) <> 'second call' then
    raise exception 'FAIL I11: notes-only change mishandled' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- I12 an unknown stage is refused
  begin
    perform public.set_application_stage(ja, 'Hired!', null);
    raise exception 'FAIL I12: unknown stage accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then ok := ok + 1;
  end;

  -- ------------------------------------------------------------ as user B
  perform set_config('request.jwt.claims', json_build_object('sub', ub, 'role', 'authenticated')::text, true);

  -- I13 B cannot change A's application
  begin
    perform public.set_application_stage(ja, 'Rejected', null);
    raise exception 'FAIL I13: user B changed user A''s stage' using errcode = 'P0003';
  exception when no_data_found then ok := ok + 1;
  end;

  -- ------------------------------------------------------------ anonymous visitor
  execute 'reset role';
  execute 'set local role anon';
  perform set_config('request.jwt.claims', '{"role":"anon"}', true);

  -- I14 anon cannot change stages
  begin
    perform public.set_application_stage(ja, 'Saved', null);
    raise exception 'FAIL I14: anonymous visitor called set_application_stage' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- I15 anon cannot call the batch writer
  begin
    perform public.ingest_apply(ua, '{}'::jsonb);
    raise exception 'FAIL I15: anonymous visitor called ingest_apply' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  execute 'reset role';
  raise exception 'ALL % INGEST TESTS PASSED - this error is expected; it rolls back all test data.', ok;
end $$;

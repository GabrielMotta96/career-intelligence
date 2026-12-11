-- ============================================================================
-- Career Intelligence — test for migration 20261211100000_connector
-- Run AFTER that migration, on a DEVELOPMENT project or a local copy. Like the other tests it
-- creates throwaway users and ALWAYS ends with an error so that everything is rolled back.
-- Expected final message:
--   ERROR: ALL 16 CONNECTOR TESTS PASSED - this error is expected; it rolls back all test data.
-- ============================================================================
do $$
declare
  ua  uuid := gen_random_uuid();
  ub  uuid := gen_random_uuid();
  ok  int := 0;
  n   bigint;
  r   jsonb;
  jid uuid := gen_random_uuid();
  run jsonb := jsonb_build_object(
    'run_key', 'ct-run-1', 'fingerprint', 'f1', 'schema_version', '1.1', 'profile_version', 'p',
    'rubric_version', 'r', 'started_at', '2026-12-05T00:00:00Z', 'finished_at', '2026-12-05T00:10:00Z',
    'status', 'success', 'discovered_count', 1, 'accepted', 1, 'new_jobs', 1, 'duplicates', 0,
    'rejected', 0, 'quarantined', 0, 'agent_errors', '[]'::jsonb, 'item_errors', '[]'::jsonb);
begin
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password,
                          email_confirmed_at, created_at, updated_at, raw_app_meta_data, raw_user_meta_data)
  values ('00000000-0000-0000-0000-000000000000', ua, 'authenticated', 'authenticated',
          'connector-test-a@example.invalid', '', now(), now(), now(), '{}', '{}'),
         ('00000000-0000-0000-0000-000000000000', ub, 'authenticated', 'authenticated',
          'connector-test-b@example.invalid', '', now(), now(), now(), '{}', '{}');

  -- C1 only service_role may call the connector functions
  if has_function_privilege('anon', 'public.ci_get_config(uuid)', 'EXECUTE')
     or has_function_privilege('authenticated', 'public.ci_get_config(uuid)', 'EXECUTE')
     or has_function_privilege('authenticated', 'public.ci_state_snapshot(uuid)', 'EXECUTE')
     or has_function_privilege('authenticated', 'public.ci_lookup_job(uuid, text, text)', 'EXECUTE')
     or has_function_privilege('anon', 'public.ci_log_call(uuid, text, text, text, integer, integer, jsonb)', 'EXECUTE')
     or has_function_privilege('authenticated', 'public.ci_ingest_context(uuid, text, text[], text[], text[])', 'EXECUTE')
     or has_function_privilege('authenticated', 'public.ci_call_begin(uuid, text, integer, text, integer)', 'EXECUTE')
     or not has_function_privilege('service_role', 'public.ci_get_config(uuid)', 'EXECUTE') then
    raise exception 'FAIL C1: connector functions reachable by dashboard/anonymous roles' using errcode = 'P0003';
  end if;
  -- ... and service_role still cannot read the preferences table directly
  if has_table_privilege('service_role', 'public.search_preferences', 'SELECT')
     or has_table_privilege('service_role', 'public.connector_calls', 'UPDATE')
     or has_table_privilege('service_role', 'public.connector_calls', 'INSERT')
     or has_table_privilege('service_role', 'public.connector_calls', 'DELETE') then
    raise exception 'FAIL C1: service_role has direct preferences access or can edit the audit log' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- data for both owners (as admin, like the SQL Editor)
  insert into public.search_preferences (owner_id, version, config, approved_at, profile_version, rubric_version, profile_text)
  values (ua, 'cfg-draft', '{"x": "draft"}', null, 'prof-2', 'rub-1', 'draft text'),
         (ua, 'cfg-1', '{"x": 1}', now() - interval '1 day', 'prof-1', 'rub-1', 'approved text'),
         (ub, 'cfg-b', '{"x": "b"}', now(), 'prof-b', 'rub-1', 'other owner');

  execute 'set local role service_role';

  -- C2 get_config returns the latest APPROVED row of that owner only
  r := public.ci_get_config(ua);
  if r ->> 'config_version' <> 'cfg-1' or r ->> 'profile_text' <> 'approved text' or r ->> 'profile_version' <> 'prof-1' then
    raise exception 'FAIL C2: wrong configuration returned: %', r ->> 'config_version' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- C3 no approved configuration -> error (ingestion must stop, never fall back)
  execute 'reset role';
  delete from public.search_preferences where owner_id = ua and version = 'cfg-1';
  execute 'set local role service_role';
  begin
    perform public.ci_get_config(ua);
    raise exception 'FAIL C3: a draft configuration was served' using errcode = 'P0003';
  exception when no_data_found then ok := ok + 1;
  end;

  -- C4 incomplete approved configuration -> error
  execute 'reset role';
  insert into public.search_preferences (owner_id, version, config, approved_at) values (ua, 'cfg-x', '{}', now());
  execute 'set local role service_role';
  begin
    perform public.ci_get_config(ua);
    raise exception 'FAIL C4: an approved configuration without versions was served' using errcode = 'P0003';
  exception when no_data_found then ok := ok + 1;
  end;

  -- C5 snapshot: one owner only, numerics as exact text, runs counted
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', 0, 'run', run,
    'jobs', jsonb_build_array(jsonb_build_object(
      'id', jid, 'canonical_url', 'https://jobs.example.com/1', 'original_url', 'https://jobs.example.com/1',
      'company', 'Northwind', 'company_norm', 'northwind', 'fuzzy_key', 'northwind|head of seo|',
      'title', 'Head of SEO', 'ats_key', 'greenhouse|1|northwind', 'availability', 'active',
      'first_seen_at', '2026-12-05T00:00:00Z', 'last_seen_at', '2026-12-05T00:00:00Z')),
    'evaluations', jsonb_build_array(jsonb_build_object(
      'job_id', jid, 'run_key', 'ct-run-1', 'profile_version', 'p', 'rubric_version', 'r',
      'config_version', 'c', 'overall_score', '93.333333333333333333333333', 'reported_score', 93.33,
      'decision', 'review', 'reported_decision', 'review', 'reasons', '[]'::jsonb,
      'server_overrides', '[]'::jsonb, 'gates', '{}'::jsonb, 'gate_status', '{}'::jsonb,
      'scores', '{}'::jsonb, 'unknown_dimensions', '[]'::jsonb, 'not_applicable_dimensions', '[]'::jsonb,
      'salary', '{}'::jsonb, 'pay_status', 'unknown', 'gaps', '[]'::jsonb, 'rationale', 'x',
      'evaluated_at', '2026-12-05T00:05:00Z'))));
  r := public.ci_state_snapshot(ua);
  if (r ->> 'runs_count')::int <> 1 or jsonb_array_length(r -> 'jobs') <> 1
     or r -> 'evaluations' -> 0 ->> 'overall_score' <> '93.333333333333333333333333'
     or jsonb_typeof(r -> 'evaluations' -> 0 -> 'overall_score') <> 'string' then
    raise exception 'FAIL C5: snapshot incomplete or inexact: %', left(r::text, 300) using errcode = 'P0003';
  end if;
  r := public.ci_state_snapshot(ub);
  if (r ->> 'runs_count')::int <> 0 or jsonb_array_length(r -> 'jobs') <> 0 then
    raise exception 'FAIL C5: snapshot leaked another owner''s rows' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- C6 lookup by ATS key, by canonical URL, and no cross-owner match
  r := public.ci_lookup_job(ua, 'greenhouse|1|northwind', 'https://nothing.example.com/');
  if not (r ->> 'found')::boolean or r ->> 'latest_decision' <> 'review' or r ? 'description' then
    raise exception 'FAIL C6: lookup by ATS key: %', r using errcode = 'P0003';
  end if;
  r := public.ci_lookup_job(ua, null, 'https://jobs.example.com/1');
  if not (r ->> 'found')::boolean then raise exception 'FAIL C6: lookup by URL' using errcode = 'P0003'; end if;
  r := public.ci_lookup_job(ub, 'greenhouse|1|northwind', 'https://jobs.example.com/1');
  if (r ->> 'found')::boolean then raise exception 'FAIL C6: cross-owner lookup matched' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- C7 lookup ignores evaluations of older sightings
  execute 'reset role';
  -- (an older-sighting evaluation from a second run)
  execute 'set local role service_role';
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', 1,
    'run', run || '{"run_key":"ct-run-2","fingerprint":"f2"}',
    'evaluations', jsonb_build_array(jsonb_build_object(
      'job_id', jid, 'run_key', 'ct-run-2', 'profile_version', 'p', 'rubric_version', 'r',
      'config_version', 'c', 'overall_score', '50', 'reported_score', 50,
      'decision', 'archived', 'reported_decision', 'archived', 'reasons', '[]'::jsonb,
      'server_overrides', '["older_sighting"]'::jsonb, 'gates', '{}'::jsonb, 'gate_status', '{}'::jsonb,
      'scores', '{}'::jsonb, 'unknown_dimensions', '[]'::jsonb, 'not_applicable_dimensions', '[]'::jsonb,
      'salary', '{}'::jsonb, 'pay_status', 'unknown', 'gaps', '[]'::jsonb, 'rationale', 'x',
      'evaluated_at', '2026-12-01T00:05:00Z'))));
  r := public.ci_lookup_job(ua, 'greenhouse|1|northwind', '');
  if r ->> 'latest_decision' <> 'review' then
    raise exception 'FAIL C7: an older sighting became the latest decision: %', r using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- C8 call log: written only through the functions; edits and direct inserts refused
  perform public.ci_log_call(ua, 'lookup_job', 'ok', 'req-1', 12, 100, '{"n": 1}');
  begin
    update public.connector_calls set outcome = 'error' where owner_id = ua;
    raise exception 'FAIL C8: audit row edited' using errcode = 'P0003';
  exception when insufficient_privilege then null;
  end;
  begin
    insert into public.connector_calls (owner_id, tool, outcome, request_id, duration_ms)
    values (ua, 'lookup_job', 'ok', 'forged', 0);
    raise exception 'FAIL C8: audit row inserted directly' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- C9 rate limit: ci_call_begin counts the call itself; refused at the limit, per tool and owner
  if not public.ci_call_begin(ua, 'lookup_job', 2, 'req-2', 10) then
    raise exception 'FAIL C9: refused below the limit' using errcode = 'P0003';
  end if;
  if not public.ci_call_begin(ua, 'lookup_job', 2, 'req-3', 10) then
    raise exception 'FAIL C9: refused below the limit (2nd)' using errcode = 'P0003';
  end if;
  if public.ci_call_begin(ua, 'lookup_job', 2, 'req-4', 10) or public.ci_call_begin(ua, 'lookup_job', 2, 'req-5', 10) then
    raise exception 'FAIL C9: allowed at the limit' using errcode = 'P0003';
  end if;
  select count(*) into n from public.connector_calls where owner_id = ua and outcome = 'rate_limited';
  if n <> 1 then raise exception 'FAIL C9: % refusal rows (expected 1 per minute)', n using errcode = 'P0003'; end if;
  if not public.ci_call_begin(ua, 'ingest_batch', 2, 'req-6', 10) or not public.ci_call_begin(ub, 'lookup_job', 2, 'req-7', 10) then
    raise exception 'FAIL C9: limit leaked across tools or owners' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- C13 ci_log_call cannot write the rows that count towards the limit
  begin
    perform public.ci_log_call(ua, 'lookup_job', 'started', 'req-8', 0, 0, '{}');
    raise exception 'FAIL C13: ci_log_call wrote a started row' using errcode = 'P0003';
  exception when invalid_parameter_value then ok := ok + 1;
  end;

  -- C14 lookup never answers with another requisition sharing the careers URL
  r := public.ci_lookup_job(ua, 'greenhouse|2|northwind', 'https://jobs.example.com/1');
  if (r ->> 'found')::boolean then
    raise exception 'FAIL C14: lookup matched a job with a different ATS key: %', r using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- C15 ingestion context: only matching jobs, this run, every count; other owners never
  r := public.ci_ingest_context(ua, 'ct-run-1', array['greenhouse|1|northwind'], '{}', '{}');
  if jsonb_array_length(r -> 'jobs') <> 1 or (r ->> 'runs_count')::int <> 2
     or jsonb_array_length(r -> 'evaluations') <> 1 or jsonb_array_length(r -> 'job_sources') <> 0 then
    raise exception 'FAIL C15: context by ATS key: %', left(r::text, 300) using errcode = 'P0003';
  end if;
  r := public.ci_ingest_context(ua, 'new-run', '{}', array['https://other.example.com/'], array['nothing']);
  if jsonb_array_length(r -> 'jobs') <> 0 or jsonb_array_length(r -> 'automation_runs') <> 0 then
    raise exception 'FAIL C15: context returned unrelated rows' using errcode = 'P0003';
  end if;
  r := public.ci_ingest_context(ub, 'ct-run-1', array['greenhouse|1|northwind'], array['https://jobs.example.com/1'], '{}');
  if jsonb_array_length(r -> 'jobs') <> 0 or jsonb_array_length(r -> 'automation_runs') <> 0 then
    raise exception 'FAIL C15: context leaked another owner''s rows' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  -- C16 ingestion context refuses oversized key lists
  begin
    perform public.ci_ingest_context(ua, 'x', (select array_agg(g::text) from generate_series(1, 101) g), '{}', '{}');
    raise exception 'FAIL C16: 101 keys accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then ok := ok + 1;
  end;

  -- C10 invalid log values are refused by constraints
  begin
    perform public.ci_log_call(ua, 'drop_tables', 'ok', 'req-3', 1, 1, '{}');
    raise exception 'FAIL C10: unknown tool logged' using errcode = 'P0003';
  exception when check_violation then ok := ok + 1;
  end;

  -- C11 the owner reads only their own call log through the dashboard role
  execute 'reset role';
  perform set_config('request.jwt.claims', json_build_object('sub', ub, 'role', 'authenticated')::text, true);
  execute 'set local role authenticated';
  select count(*) into n from public.connector_calls where owner_id <> ub;
  if n <> 0 then raise exception 'FAIL C11: another owner''s call log visible' using errcode = 'P0003'; end if;
  select count(*) into n from public.connector_calls;
  if n <> 1 then raise exception 'FAIL C11: own call log not visible (% rows)', n using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- C12 the dashboard role cannot call the snapshot even for itself
  begin
    perform public.ci_state_snapshot(ub);
    raise exception 'FAIL C12: dashboard role called ci_state_snapshot' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  raise exception 'ALL % CONNECTOR TESTS PASSED - this error is expected; it rolls back all test data.', ok
    using errcode = 'P0001';
end $$;

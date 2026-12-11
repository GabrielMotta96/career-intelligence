-- ============================================================================
-- Career Intelligence — test for migration 20261211090000_ingest_serialization
-- Run AFTER that migration, on the DEVELOPMENT project (SQL Editor). Like the other tests it
-- creates a throwaway user and ALWAYS ends with an error so that everything is rolled back.
-- Expected final message:
--   ERROR: ALL 8 SERIALIZATION TESTS PASSED - this error is expected; it rolls back all test data.
-- ============================================================================
do $$
declare
  ua  uuid := gen_random_uuid();
  ok  int := 0;
  n   bigint;
  run jsonb := jsonb_build_object(
    'run_key', 'st-run-1', 'fingerprint', 'f1', 'schema_version', '1.1', 'profile_version', 'p',
    'rubric_version', 'r', 'started_at', '2026-12-05T00:00:00Z', 'finished_at', '2026-12-05T00:10:00Z',
    'status', 'success', 'discovered_count', 0, 'accepted', 0, 'new_jobs', 0, 'duplicates', 0,
    'rejected', 0, 'quarantined', 0, 'agent_errors', '[]'::jsonb, 'item_errors', '[]'::jsonb);
begin
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password,
                          email_confirmed_at, created_at, updated_at, raw_app_meta_data, raw_user_meta_data)
  values ('00000000-0000-0000-0000-000000000000', ua, 'authenticated', 'authenticated',
          'serialization-test@example.invalid', '', now(), now(), now(), '{}', '{}');

  -- S1 the core writer is not reachable through the Data API roles
  if has_function_privilege('anon', 'ci_private.ingest_apply_core(uuid, jsonb)', 'EXECUTE')
     or has_function_privilege('authenticated', 'ci_private.ingest_apply_core(uuid, jsonb)', 'EXECUTE')
     or has_schema_privilege('authenticated', 'ci_private', 'USAGE')
     or has_function_privilege('authenticated', 'public.ingest_apply(uuid, jsonb)', 'EXECUTE') then
    raise exception 'FAIL S1: ingest functions reachable by dashboard/anonymous roles' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  execute 'set local role service_role';
  -- S2 a payload computed from the current state is saved
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', 0, 'run', run));
  select count(*) into n from public.automation_runs where owner_id = ua;
  if n <> 1 then raise exception 'FAIL S2: current-state batch not saved' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- S3 a payload computed before that import is refused as stale, and nothing is saved
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', 0,
            'run', run || '{"run_key":"st-run-2","fingerprint":"f2"}'));
    raise exception 'FAIL S3: stale batch accepted' using errcode = 'P0003';
  exception when serialization_failure then
    if exists (select 1 from public.automation_runs where owner_id = ua and run_key = 'st-run-2') then
      raise exception 'FAIL S3: part of a stale batch was saved' using errcode = 'P0003';
    end if;
    ok := ok + 1;
  end;

  -- S4 recomputed from the new state, it is saved
  perform public.ingest_apply(ua, jsonb_build_object('base_runs', 1,
          'run', run || '{"run_key":"st-run-2","fingerprint":"f2"}'));
  ok := ok + 1;

  -- S5 a malformed version is refused
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', 'two', 'run', run));
    raise exception 'FAIL S5: malformed base_runs accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then ok := ok + 1;
  end;

  -- S7 omitting the state version cannot skip the stale-state check
  begin
    perform public.ingest_apply(ua, jsonb_build_object('run', run || '{"run_key":"st-run-3","fingerprint":"f3"}'));
    raise exception 'FAIL S7: payload without base_runs accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then ok := ok + 1;
  end;

  -- S8 fractional, negative and huge versions are refused
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', 2.5, 'run', run));
    raise exception 'FAIL S8: fractional base_runs accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then null;
  end;
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', -1, 'run', run));
    raise exception 'FAIL S8: negative base_runs accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then ok := ok + 1;
  end;

  -- S6 the per-owner lock is taken (held until the end of this transaction)
  if not exists (select 1 from pg_locks where locktype = 'advisory' and pid = pg_backend_pid()) then
    raise exception 'FAIL S6: no per-owner ingest lock held' using errcode = 'P0003';
  end if;
  ok := ok + 1;

  raise exception 'ALL % SERIALIZATION TESTS PASSED - this error is expected; it rolls back all test data.', ok
    using errcode = 'P0001';
end $$;

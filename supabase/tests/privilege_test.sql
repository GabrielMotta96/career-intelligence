-- ============================================================================
-- Career Intelligence — test for migration 20261211110000_service_role_write_hardening
-- Run AFTER that migration, on a DEVELOPMENT project or a local copy. Like the other tests it
-- creates throwaway users and ALWAYS ends with an error so that everything is rolled back.
-- Expected final message:
--   ERROR: ALL 10 PRIVILEGE TESTS PASSED - this error is expected; it rolls back all test data.
-- ============================================================================
do $$
declare
  ua  uuid := gen_random_uuid();
  ub  uuid := gen_random_uuid();
  ok  int := 0;
  n   bigint;
  t   text;
  ja  uuid := gen_random_uuid();
  jb  uuid := gen_random_uuid();
  tables text[] := array['automation_runs', 'jobs', 'evaluations', 'sources', 'source_checks', 'job_sources',
                         'applications', 'application_stage_history', 'quarantine', 'ingestion_audit'];
  run jsonb := jsonb_build_object(
    'run_key', 'pt-run-1', 'fingerprint', 'f1', 'schema_version', '1.1', 'profile_version', 'p',
    'rubric_version', 'r', 'started_at', '2026-12-05T00:00:00Z', 'finished_at', '2026-12-05T00:10:00Z',
    'status', 'success', 'discovered_count', 1, 'accepted', 1, 'new_jobs', 1, 'duplicates', 0,
    'rejected', 0, 'quarantined', 0, 'agent_errors', '[]'::jsonb, 'item_errors', '[]'::jsonb);
  job jsonb := jsonb_build_object(
    'canonical_url', 'https://jobs.example.com/pt', 'original_url', 'https://jobs.example.com/pt',
    'company', 'Fictional Co', 'company_norm', 'fictional', 'fuzzy_key', 'fictional|role|', 'title', 'Role',
    'availability', 'active', 'first_seen_at', '2026-12-05T00:00:00Z', 'last_seen_at', '2026-12-05T00:00:00Z');
  payload_a jsonb;
  payload_b jsonb;
begin
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password,
                          email_confirmed_at, created_at, updated_at, raw_app_meta_data, raw_user_meta_data)
  values ('00000000-0000-0000-0000-000000000000', ua, 'authenticated', 'authenticated',
          'privilege-test-a@example.invalid', '', now(), now(), now(), '{}', '{}'),
         ('00000000-0000-0000-0000-000000000000', ub, 'authenticated', 'authenticated',
          'privilege-test-b@example.invalid', '', now(), now(), now(), '{}', '{}');
  payload_a := jsonb_build_object('base_runs', 0, 'run', run, 'jobs', jsonb_build_array(job || jsonb_build_object('id', ja)),
    'applications', jsonb_build_array(jsonb_build_object('job_id', ja, 'stage', 'New', 'is_new', true,
      'history', jsonb_build_array(jsonb_build_object('stage', 'New')))));
  payload_b := jsonb_build_object('base_runs', 0, 'run', run, 'jobs', jsonb_build_array(job || jsonb_build_object('id', jb)),
    'applications', jsonb_build_array(jsonb_build_object('job_id', jb, 'stage', 'New', 'is_new', true,
      'history', jsonb_build_array(jsonb_build_object('stage', 'New')))));

  -- P1 catalogue: service_role keeps SELECT only; the import functions are definer + fixed path
  foreach t in array tables loop
    if not has_table_privilege('service_role', 'public.' || t, 'SELECT')
       or has_table_privilege('service_role', 'public.' || t, 'INSERT')
       or has_table_privilege('service_role', 'public.' || t, 'UPDATE')
       or has_table_privilege('service_role', 'public.' || t, 'DELETE')
       or has_table_privilege('service_role', 'public.' || t, 'TRUNCATE')
       or has_table_privilege('service_role', 'public.' || t, 'TRIGGER')
       or has_table_privilege('service_role', 'public.' || t, 'REFERENCES') then
      raise exception 'FAIL P1: service_role privileges on % are not SELECT-only', t using errcode = 'P0003';
    end if;
  end loop;
  select count(*) into n from pg_proc
   where oid in ('public.ingest_apply(uuid, jsonb)'::regprocedure, 'ci_private.ingest_apply_core(uuid, jsonb)'::regprocedure)
     and prosecdef and proconfig @> array['search_path=""'];
  if n <> 2 then raise exception 'FAIL P1: import functions not definer with a fixed search_path' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- P2 nobody but the owner may call the core (the lock and base_runs check cannot be skipped)
  if has_function_privilege('service_role', 'ci_private.ingest_apply_core(uuid, jsonb)', 'EXECUTE')
     or has_function_privilege('authenticated', 'ci_private.ingest_apply_core(uuid, jsonb)', 'EXECUTE')
     or has_function_privilege('anon', 'ci_private.ingest_apply_core(uuid, jsonb)', 'EXECUTE')
     or has_schema_privilege('service_role', 'ci_private', 'USAGE')
     or has_function_privilege('anon', 'public.ingest_apply(uuid, jsonb)', 'EXECUTE')
     or has_function_privilege('authenticated', 'public.ingest_apply(uuid, jsonb)', 'EXECUTE')
     or not has_function_privilege('service_role', 'public.ingest_apply(uuid, jsonb)', 'EXECUTE') then
    raise exception 'FAIL P2: wrong execute grants on the import functions' using errcode = 'P0003';
  end if;
  execute 'set local role service_role';
  begin
    perform ci_private.ingest_apply_core(ua, payload_a - 'base_runs');
    raise exception 'FAIL P2: service_role called the core directly' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- P3 direct writes by service_role are refused (insert, update, delete, truncate)
  begin
    insert into public.automation_runs (owner_id, run_key, fingerprint, schema_version, profile_version,
      rubric_version, started_at, finished_at, status, discovered_count, accepted, new_jobs, duplicates,
      rejected, quarantined) values (ua, 'forged', 'x', '1.1', 'p', 'r', now(), now(), 'success', 0, 0, 0, 0, 0, 0);
    raise exception 'FAIL P3: direct insert accepted' using errcode = 'P0003';
  exception when insufficient_privilege then null;
  end;
  begin
    update public.jobs set title = 'forged' where owner_id = ua;
    raise exception 'FAIL P3: direct update accepted' using errcode = 'P0003';
  exception when insufficient_privilege then null;
  end;
  begin
    delete from public.applications where owner_id = ua;
    raise exception 'FAIL P3: direct delete accepted' using errcode = 'P0003';
  exception when insufficient_privilege then null;
  end;
  begin
    truncate public.quarantine;
    raise exception 'FAIL P3: truncate accepted' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- P4 the authorized import through ingest_apply works, for each owner separately
  perform public.ingest_apply(ua, payload_a);
  perform public.ingest_apply(ub, payload_b);
  select count(*) into n from public.jobs where (owner_id = ua and id = ja) or (owner_id = ub and id = jb);
  if n <> 2 then raise exception 'FAIL P4: authorized import did not save (% jobs)', n using errcode = 'P0003'; end if;
  select count(*) into n from public.applications where job_id in (ja, jb);
  if n <> 2 then raise exception 'FAIL P4: applications not saved' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- P5 validation still applies: base_runs mandatory, stale state refused
  begin
    perform public.ingest_apply(ua, payload_a - 'base_runs');
    raise exception 'FAIL P5: import without base_runs accepted' using errcode = 'P0003';
  exception when invalid_parameter_value then null;
  end;
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', 0, 'run', run || '{"run_key":"pt-run-2"}'));
    raise exception 'FAIL P5: stale import accepted' using errcode = 'P0003';
  exception when serialization_failure then ok := ok + 1;
  end;

  -- P6 owner isolation: one owner cannot overwrite another owner's job through the definer function
  begin
    perform public.ingest_apply(ua, jsonb_build_object('base_runs', 1,
      'run', run || '{"run_key":"pt-run-3"}', 'jobs', jsonb_build_array(job || jsonb_build_object('id', jb, 'title', 'stolen'))));
    raise exception 'FAIL P6: a job of another owner was written' using errcode = 'P0003';
  exception when unique_violation then null;
  end;
  select count(*) into n from public.jobs where id = jb and owner_id = ub and title = 'Role';
  if n <> 1 then raise exception 'FAIL P6: the other owner''s job changed' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- P7 duplicate prevention: the same run cannot be saved twice
  begin
    perform public.ingest_apply(ua, payload_a || '{"base_runs": 1}');
    raise exception 'FAIL P7: duplicate run saved' using errcode = 'P0003';
  exception when unique_violation then ok := ok + 1;
  end;

  -- P8 service_role can still read every table (backups, importer state load)
  foreach t in array tables loop
    execute format('select count(*) from public.%I where owner_id = $1', t) into n using ua;
  end loop;
  select count(*) into n from public.jobs where owner_id = ua;
  if n <> 1 then raise exception 'FAIL P8: service_role read returned % rows', n using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- P9 dashboard (authenticated, RLS): own rows only; favorite and stage changes still work
  execute 'reset role';
  perform set_config('request.jwt.claims', json_build_object('sub', ub, 'role', 'authenticated')::text, true);
  execute 'set local role authenticated';
  select count(*) into n from public.jobs;
  if n <> 1 then raise exception 'FAIL P9: RLS shows % jobs to owner b', n using errcode = 'P0003'; end if;
  update public.jobs set favorite = true where id = jb;
  update public.jobs set favorite = true where id = ja;  -- another owner's job: RLS hides it
  perform public.set_application_stage(jb, 'Applied', 'fictional note');
  execute 'reset role';
  select count(*) into n from public.jobs where (id = jb and favorite) or (id = ja and favorite);
  if n <> 1 then raise exception 'FAIL P9: favorite update wrong (% rows)', n using errcode = 'P0003'; end if;
  select count(*) into n from public.applications where job_id = jb and stage = 'Applied' and stage_set_manually;
  if n <> 1 then raise exception 'FAIL P9: stage change not saved' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- P10 the dashboard role still cannot write imports or call the core
  perform set_config('request.jwt.claims', json_build_object('sub', ub, 'role', 'authenticated')::text, true);
  execute 'set local role authenticated';
  begin
    perform public.ingest_apply(ub, payload_b || '{"base_runs": 1}');
    raise exception 'FAIL P10: dashboard role called ingest_apply' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  raise exception 'ALL % PRIVILEGE TESTS PASSED - this error is expected; it rolls back all test data.', ok
    using errcode = 'P0001';
end $$;

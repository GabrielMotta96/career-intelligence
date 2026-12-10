-- ============================================================================
-- Career Intelligence — two-user access test (run in the Supabase SQL Editor)
--
-- Run AFTER the migration, on the DEVELOPMENT project only.
-- The whole test is one DO block. It creates two throwaway users (A and B) with fake
-- rows, checks the access rules, and then ALWAYS raises an error at the end so that
-- Postgres rolls back everything it created. Nothing persists.
--
-- Expected final message:
--   ERROR: ALL 24 ACCESS TESTS PASSED - this error is expected; it rolls back all test data.
-- Any other message starting with "FAIL" names the rule that is broken.
-- ============================================================================
do $$
declare
  ua   uuid := gen_random_uuid();          -- test user A (owner of the data)
  ub   uuid := gen_random_uuid();          -- test user B (must see nothing of A)
  run  uuid;
  ja   uuid;
  ja2  uuid;
  src  uuid;
  n    bigint;
  t    text;
  ok   int := 0;
  good_gates jsonb := '{"geography":"pass","language":"pass","authorization":"pass",
                        "attendance":"pass","mandatory_qualifications":"pass"}';
begin
  -- ------------------------------------------------------------ setup (as admin)
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password,
                          email_confirmed_at, created_at, updated_at,
                          raw_app_meta_data, raw_user_meta_data)
  values ('00000000-0000-0000-0000-000000000000', ua, 'authenticated', 'authenticated',
          'rls-test-a@example.invalid', '', now(), now(), now(), '{}', '{}'),
         ('00000000-0000-0000-0000-000000000000', ub, 'authenticated', 'authenticated',
          'rls-test-b@example.invalid', '', now(), now(), now(), '{}', '{}');

  insert into public.automation_runs (owner_id, run_key, fingerprint, schema_version,
         profile_version, rubric_version, started_at, finished_at, status, discovered_count)
  values (ua, 'test-run', 'x', '1.1', 'p', 'r', now(), now(), 'success', 1)
  returning id into run;

  insert into public.jobs (owner_id, canonical_url, original_url, ats_provider, ats_id, ats_key,
         company, company_norm, fuzzy_key, title, first_seen_at, last_seen_at, availability)
  values (ua, 'https://jobs.example.com/a', 'https://jobs.example.com/a', 'greenhouse', '1',
          'greenhouse|1|acme', 'Acme', 'acme', 'acme|head of seo|', 'Head of SEO', now(), now(), 'active')
  returning id into ja;

  insert into public.evaluations (owner_id, job_id, run_id, profile_version, rubric_version,
         config_version, overall_score, decision, reported_decision, reasons, gates, gate_status,
         scores, salary, pay_status, gaps, rationale, evaluated_at)
  values (ua, ja, run, 'p', 'r', 'c', 95, 'qualified', 'qualified', '[]', '{}', good_gates,
          '{}', '{}', 'meets', '[]', 'test', now());

  insert into public.applications (owner_id, job_id) values (ua, ja);
  insert into public.sources (owner_id, name, source_type) values (ua, 'Test Board', 'board')
  returning id into src;
  insert into public.job_sources (owner_id, job_id, source_id, listing_url, run_id, discovered_at)
  values (ua, ja, src, 'https://board.example.org/1', run, now());
  insert into public.source_checks (owner_id, source_id, run_id, status, checked_at)
  values (ua, src, run, 'success', now());
  insert into public.quarantine (owner_id, run_id, item, reasons) values (ua, run, '{}', '[]');
  insert into public.ingestion_audit (owner_id, run_key, outcome) values (ua, 'test-run', 'success');
  insert into public.search_preferences (owner_id, version, config) values (ua, 't', '{}');
  insert into public.application_stage_history (owner_id, job_id, stage, changed_by)
  values (ua, ja, 'New', 'system');

  -- ------------------------------------------------------------ integrity rules (as admin)
  -- T1 qualified with a missing gate is refused
  begin
    insert into public.evaluations (owner_id, job_id, run_id, profile_version, rubric_version,
           config_version, overall_score, decision, reported_decision, reasons, gates, gate_status,
           scores, salary, pay_status, gaps, rationale, evaluated_at)
    values (ua, ja, gen_random_uuid(), 'p', 'r', 'c', 95, 'qualified', 'qualified', '[]', '{}',
            '{"geography":"pass"}', '{}', '{}', 'meets', '[]', 'test', now());
    raise exception 'FAIL T1: qualified accepted with missing gates' using errcode = 'P0003';
  exception when check_violation then ok := ok + 1;
  end;

  -- T2 qualified at exactly 90 is refused
  begin
    insert into public.evaluations (owner_id, job_id, run_id, profile_version, rubric_version,
           config_version, overall_score, decision, reported_decision, reasons, gates, gate_status,
           scores, salary, pay_status, gaps, rationale, evaluated_at)
    values (ua, ja, run, 'p', 'r', 'c2', 90, 'qualified', 'qualified', '[]', '{}', good_gates,
            '{}', '{}', 'meets', '[]', 'test', now());
    raise exception 'FAIL T2: qualified accepted at score 90' using errcode = 'P0003';
  exception when check_violation then ok := ok + 1;
  end;

  -- T3 evaluations cannot be updated, even by admin
  begin
    update public.evaluations set rationale = 'changed' where job_id = ja;
    raise exception 'FAIL T3: evaluation was updated' using errcode = 'P0003';
  exception when raise_exception then
    if sqlerrm like 'FAIL%' then raise; end if;
    ok := ok + 1;
  end;

  -- T4 evaluations cannot be deleted, even by admin
  begin
    delete from public.evaluations where job_id = ja;
    raise exception 'FAIL T4: evaluation was deleted' using errcode = 'P0003';
  exception when raise_exception then
    if sqlerrm like 'FAIL%' then raise; end if;
    ok := ok + 1;
  end;

  -- T5 the same ATS key cannot be stored twice for one owner
  begin
    insert into public.jobs (owner_id, canonical_url, original_url, ats_key, company, company_norm,
           fuzzy_key, title, first_seen_at, last_seen_at)
    values (ua, 'https://other.example.com/x', 'https://other.example.com/x', 'greenhouse|1|acme',
            'Acme', 'acme', 'k', 'Dup', now(), now());
    raise exception 'FAIL T5: duplicate ATS key accepted' using errcode = 'P0003';
  exception when unique_violation then ok := ok + 1;
  end;

  -- T6 same URL with a different ATS key IS allowed (distinct requisitions)
  insert into public.jobs (owner_id, canonical_url, original_url, ats_provider, ats_id, ats_key,
         company, company_norm, fuzzy_key, title, first_seen_at, last_seen_at)
  values (ua, 'https://jobs.example.com/a', 'https://jobs.example.com/a', 'greenhouse', '2',
          'greenhouse|2|acme', 'Acme', 'acme', 'acme|director of seo|', 'Director of SEO', now(), now())
  returning id into ja2;
  ok := ok + 1;

  -- ------------------------------------------------------------ user B: sees and changes nothing of A
  execute 'set local role authenticated';
  perform set_config('request.jwt.claims', json_build_object('sub', ub, 'role', 'authenticated')::text, true);

  -- T7 B reads zero rows in every table
  foreach t in array array['automation_runs','jobs','evaluations','sources','source_checks',
                           'job_sources','applications','application_stage_history',
                           'quarantine','ingestion_audit','search_preferences'] loop
    execute format('select count(*) from public.%I', t) into n;
    if n <> 0 then raise exception 'FAIL T7: user B can read % row(s) of %', n, t using errcode = 'P0003'; end if;
  end loop;
  ok := ok + 1;

  -- T8 B cannot change A's application stage
  update public.applications set stage = 'Saved' where job_id = ja;
  get diagnostics n = row_count;
  if n <> 0 then raise exception 'FAIL T8: user B changed A''s application' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- T9 B cannot favorite A's job
  update public.jobs set favorite = true where id = ja;
  get diagnostics n = row_count;
  if n <> 0 then raise exception 'FAIL T9: user B changed A''s job' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- T10 B cannot create an application on A's behalf
  begin
    insert into public.applications (owner_id, job_id) values (ua, ja);
    raise exception 'FAIL T10: user B inserted a row owned by A' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- T11 B cannot attach an application to A's job
  begin
    insert into public.applications (owner_id, job_id) values (ub, ja);
    raise exception 'FAIL T11: user B attached to A''s job' using errcode = 'P0003';
  exception when foreign_key_violation or insufficient_privilege then ok := ok + 1;
  end;

  -- T12 the dashboard role cannot create jobs
  begin
    insert into public.jobs (owner_id, canonical_url, original_url, company, company_norm,
           fuzzy_key, title, first_seen_at, last_seen_at)
    values (ub, 'https://x.example.com', 'https://x.example.com', 'X', 'x', 'x', 'X', now(), now());
    raise exception 'FAIL T12: dashboard role inserted a job' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- T13 the dashboard role cannot create evaluations
  begin
    insert into public.evaluations (owner_id, job_id, run_id, profile_version, rubric_version,
           config_version, decision, reported_decision, reasons, gates, gate_status, scores,
           salary, pay_status, gaps, rationale, evaluated_at)
    values (ub, ja, run, 'p', 'r', 'c', 'review', 'review', '[]', '{}', '{}', '{}', '{}',
            'unknown', '[]', 'x', now());
    raise exception 'FAIL T13: dashboard role inserted an evaluation' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- ------------------------------------------------------------ user A: own data, limited writes
  perform set_config('request.jwt.claims', json_build_object('sub', ua, 'role', 'authenticated')::text, true);

  -- T14 A reads own rows
  select count(*) into n from public.jobs;
  if n <> 2 then raise exception 'FAIL T14: user A sees % jobs, expected 2', n using errcode = 'P0003'; end if;
  select count(*) into n from public.evaluations;
  if n <> 1 then raise exception 'FAIL T14: user A sees % evaluations, expected 1', n using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- T15 A changes own application stage (updated_at trigger fires)
  update public.applications set stage = 'Applied', stage_set_manually = true, notes = 'test'
   where job_id = ja;
  get diagnostics n = row_count;
  if n <> 1 then raise exception 'FAIL T15: user A could not update own application' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- T16 A favorites own job
  update public.jobs set favorite = true where id = ja;
  get diagnostics n = row_count;
  if n <> 1 then raise exception 'FAIL T16: user A could not favorite own job' using errcode = 'P0003'; end if;
  ok := ok + 1;

  -- T17 A cannot edit job content (only "favorite" is writable)
  begin
    update public.jobs set title = 'Hacked' where id = ja;
    raise exception 'FAIL T17: user A edited a job title' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- T18 A cannot move an application to another owner
  begin
    update public.applications set owner_id = ub where job_id = ja;
    raise exception 'FAIL T18: user A changed application owner' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- T19 A cannot delete applications
  begin
    delete from public.applications where job_id = ja;
    raise exception 'FAIL T19: user A deleted an application' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- T20 A may append own "user" stage history
  insert into public.application_stage_history (owner_id, job_id, stage, changed_by)
  values (ua, ja, 'Applied', 'user');
  ok := ok + 1;

  -- T21 A cannot forge "system" history entries
  begin
    insert into public.application_stage_history (owner_id, job_id, stage, changed_by)
    values (ua, ja, 'Offer', 'system');
    raise exception 'FAIL T21: user A forged a system history entry' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- T22 A cannot modify evaluations
  begin
    update public.evaluations set decision = 'qualified' where job_id = ja;
    raise exception 'FAIL T22: user A modified an evaluation' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- T23 A cannot change search preferences through the dashboard
  begin
    update public.search_preferences set config = '{"hacked":true}' where owner_id = ua;
    raise exception 'FAIL T23: user A changed search preferences' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  -- ------------------------------------------------------------ anonymous visitor
  execute 'reset role';
  execute 'set local role anon';
  perform set_config('request.jwt.claims', '{"role":"anon"}', true);

  -- T24 anon cannot read anything
  begin
    select count(*) into n from public.jobs;
    raise exception 'FAIL T24: anonymous visitor can query jobs' using errcode = 'P0003';
  exception when insufficient_privilege then ok := ok + 1;
  end;

  execute 'reset role';
  raise exception 'ALL % ACCESS TESTS PASSED - this error is expected; it rolls back all test data.', ok;
end $$;

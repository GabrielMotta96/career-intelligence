-- ============================================================================
-- Career Intelligence — migration 20261211110000_service_role_write_hardening   (PROPOSED)
--
-- NOT APPLIED to any Supabase project. Apply only after the owner approves, after
-- 20261211100000_connector.sql, following supabase/APPLY.md section 12. Tested locally
-- (supabase/tests/privilege_test.sql plus every earlier SQL suite).
--
-- Why: every Supabase secret key (the import script's and the connector's) acts as
-- service_role, which could INSERT into every Career Intelligence table and UPDATE jobs,
-- sources and applications directly through the Data API, for every owner. Those rights
-- existed only because the import function ran with the caller's privileges.
--
-- What:
--   * ingest_apply (public wrapper: owner lock + mandatory base_runs) and its core in the
--     private schema run as their owner (SECURITY DEFINER, search_path = '', every object
--     schema-qualified). service_role may execute ONLY the wrapper; nobody but the owner
--     may execute the core, so the lock and the stale-state check cannot be bypassed.
--   * service_role loses INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES and TRIGGER on all
--     Career Intelligence tables and its usage of schema ci_private. It KEEPS SELECT
--     (backups and the importer's state load need it).
--   * Unchanged: the dashboard (authenticated role, RLS), set_application_stage, the
--     connector functions (connector_calls is already written only through definer
--     functions), and restores (run in the SQL Editor as the database owner).
-- Changes no data. Rollback: supabase/rollback/20261211110000_service_role_write_hardening.down.sql
-- ============================================================================
begin;

-- The definer must be able to write the tables (it is their owner in Supabase: postgres).
do $$
declare
  v_owner text := (select pg_get_userbyid(p.proowner) from pg_proc p
                    where p.oid = 'ci_private.ingest_apply_core(uuid, jsonb)'::regprocedure);
  t text;
begin
  foreach t in array array['automation_runs', 'jobs', 'evaluations', 'sources', 'source_checks',
                           'job_sources', 'applications', 'application_stage_history', 'quarantine',
                           'ingestion_audit'] loop
    if not has_table_privilege(v_owner, 'public.' || t, 'INSERT') then
      raise exception 'migration 7: function owner % cannot insert into public.% — apply as the table owner', v_owner, t;
    end if;
  end loop;
end $$;

-- ---------------------------------------------------------------- import functions
alter function ci_private.ingest_apply_core(uuid, jsonb) security definer;
alter function ci_private.ingest_apply_core(uuid, jsonb) set search_path = '';
revoke execute on function ci_private.ingest_apply_core(uuid, jsonb)
  from public, anon, authenticated, service_role;

alter function public.ingest_apply(uuid, jsonb) security definer;
alter function public.ingest_apply(uuid, jsonb) set search_path = '';
revoke execute on function public.ingest_apply(uuid, jsonb) from public, anon, authenticated;
grant  execute on function public.ingest_apply(uuid, jsonb) to service_role;

revoke usage on schema ci_private from service_role;

-- ---------------------------------------------------------------- table writes
revoke insert, update, delete, truncate, references, trigger on
  public.automation_runs, public.jobs, public.evaluations, public.sources,
  public.source_checks, public.job_sources, public.applications,
  public.application_stage_history, public.quarantine, public.ingestion_audit
  from service_role;
grant select on
  public.automation_runs, public.jobs, public.evaluations, public.sources,
  public.source_checks, public.job_sources, public.applications,
  public.application_stage_history, public.quarantine, public.ingestion_audit
  to service_role;

commit;

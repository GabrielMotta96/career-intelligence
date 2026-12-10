-- ============================================================================
-- Career Intelligence — migration 20261210190000_service_role_grants
--
-- Why: in the dev project, service_role (the secret key) does NOT receive automatic
-- privileges on new tables. Running supabase/tests/ingest_test.sql there failed with
-- "permission denied for table automation_runs". The earlier local test environment had
-- assumed automatic grants, which hid this.
--
-- What: grants service_role exactly what the import needs, and nothing more:
--   * SELECT  to load the owner's current data (scripts/import_batch.py)
--   * INSERT  for ingest_apply
--   * UPDATE  only where ingest_apply upserts (jobs, sources, applications)
-- No DELETE, no TRUNCATE, nothing on search_preferences. Changes no data.
-- ============================================================================
begin;

grant select, insert on
  public.automation_runs, public.jobs, public.evaluations, public.sources,
  public.source_checks, public.job_sources, public.applications,
  public.application_stage_history, public.quarantine, public.ingestion_audit
  to service_role;

grant update on public.jobs, public.sources, public.applications to service_role;

commit;

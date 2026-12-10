-- ============================================================================
-- Career Intelligence — migration 20261210200000_service_role_least_privilege
--
-- Why: the dev project gives service_role TRUNCATE, REFERENCES and TRIGGER on every
-- new table (found with a has_table_privilege query on 2026-12-10). TRUNCATE empties a
-- table without firing the row triggers that keep evaluations, stage history and the
-- audit log append-only. The import never needs any of the three, so they are removed.
-- After this, service_role has only what 20261210190000_service_role_grants.sql gave it.
-- Changes no data. The dev reset script runs as the SQL Editor's admin role, not as
-- service_role, so it keeps working.
-- ============================================================================
begin;

revoke truncate, references, trigger on
  public.automation_runs, public.jobs, public.evaluations, public.sources,
  public.source_checks, public.job_sources, public.applications,
  public.application_stage_history, public.quarantine, public.ingestion_audit,
  public.search_preferences
  from service_role;

commit;

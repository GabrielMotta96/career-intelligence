-- ============================================================================
-- Rollback of migration 20261211110000_service_role_write_hardening (only if it must be undone).
-- Restores exactly the privileges and function modes of migrations 1–6: the import functions
-- run with the caller's privileges again, and service_role regains direct INSERT on the
-- Career Intelligence tables and UPDATE on jobs, sources and applications.
-- Changes no data. Run in the SQL Editor; all-or-nothing.
-- ============================================================================
begin;

alter function public.ingest_apply(uuid, jsonb) security invoker;
alter function ci_private.ingest_apply_core(uuid, jsonb) security invoker;
grant usage on schema ci_private to service_role;
grant execute on function ci_private.ingest_apply_core(uuid, jsonb) to service_role;

grant select, insert on
  public.automation_runs, public.jobs, public.evaluations, public.sources,
  public.source_checks, public.job_sources, public.applications,
  public.application_stage_history, public.quarantine, public.ingestion_audit
  to service_role;
grant update on public.jobs, public.sources, public.applications to service_role;

commit;

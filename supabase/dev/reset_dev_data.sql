-- ============================================================================
-- Career Intelligence — DEVELOPMENT ONLY: delete all job data
--
-- DESTRUCTIVE. Run only on the development project, only when you want to start over
-- (for example, to remove the fictional mock data before the first real batch).
-- Deletes every row in the 11 Career Intelligence tables, for all users, including the
-- append-only history. Keeps the tables, functions, security rules and your login user.
-- TRUNCATE is used because the history tables refuse row-by-row DELETE by design.
-- ============================================================================
begin;
truncate table
  public.ingestion_audit, public.quarantine, public.application_stage_history,
  public.applications, public.job_sources, public.source_checks, public.sources,
  public.evaluations, public.jobs, public.automation_runs, public.search_preferences
  restart identity;
commit;

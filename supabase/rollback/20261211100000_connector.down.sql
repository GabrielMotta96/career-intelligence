-- ============================================================================
-- Rollback of migration 20261211100000_connector (only if it must be undone).
-- Disable the ci-connector Edge Function FIRST (it needs these functions).
-- WARNING: drops the connector audit log (connector_calls) and the profile columns added to
-- search_preferences. Take a backup first if they hold anything you want to keep.
-- Run in the SQL Editor; all-or-nothing.
-- ============================================================================
begin;
drop function public.ci_log_call(uuid, text, text, text, integer, integer, jsonb);
drop function public.ci_call_begin(uuid, text, integer, text, integer);
drop function public.ci_lookup_job(uuid, text, text);
drop function public.ci_ingest_context(uuid, text, text[], text[], text[]);
drop function public.ci_state_snapshot(uuid);
drop function public.ci_get_config(uuid);
drop table public.connector_calls;
alter table public.search_preferences
  drop column created_at, drop column profile_text, drop column rubric_version, drop column profile_version;
commit;

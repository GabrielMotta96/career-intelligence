-- ============================================================================
-- Rollback of migration 20261211090000_ingest_serialization (only if it must be undone).
-- Restores ingest_apply exactly as before: removes the per-owner lock and stale-state check.
-- Changes no data. Run in the SQL Editor; all-or-nothing.
-- ============================================================================
begin;
drop function public.ingest_apply(uuid, jsonb);
alter function ci_private.ingest_apply_core(uuid, jsonb) set schema public;
alter function public.ingest_apply_core(uuid, jsonb) rename to ingest_apply;
revoke execute on function public.ingest_apply(uuid, jsonb) from public, anon, authenticated;
grant  execute on function public.ingest_apply(uuid, jsonb) to service_role;
drop schema ci_private;
commit;

-- ============================================================================
-- Career Intelligence — migration 20261211090000_ingest_serialization   (PROPOSED)
--
-- NOT APPLIED to any Supabase project. Apply only after the candidate approves, following
-- supabase/APPLY.md. Tested locally (supabase/tests/ingest_serialization_test.sql).
--
-- Why: an import reads the owner's data, computes the changes, then calls ingest_apply.
-- If two imports overlap (e.g. a scheduled Cowork run and a manual import), the second
-- one was computed from an older state: it could write older job details over newer ones
-- (lost update) or create the same job twice when it has no ATS id.
--
-- What:
--   * The existing writer moves, unchanged, to ci_private.ingest_apply_core. That schema is
--     not exposed by the Data API, so the check below cannot be bypassed through it.
--   * A new public.ingest_apply (same name, arguments and result) first takes a per-owner
--     transaction lock (imports for one owner run one at a time), then REQUIRES the payload
--     to say which state it was computed from ("base_runs" = number of runs it saw; a
--     payload without it is refused, so the check cannot be skipped by omitting it), and
--     refuses it if another import committed in between: error 40001 "stale state". The
--     importer then re-reads and recomputes (scripts/import_batch.py and the Edge Function
--     do this). Runs are never deleted (no delete grant, immutable), so the count only grows.
--   * Grants are unchanged in effect: only service_role may call ingest_apply.
-- Changes no data. Rollback: see docs/COWORK_INTEGRATION_PLAN.md (Rollback).
-- ============================================================================
begin;

create schema if not exists ci_private;
revoke all on schema ci_private from public, anon, authenticated;
grant usage on schema ci_private to service_role;

alter function public.ingest_apply(uuid, jsonb) rename to ingest_apply_core;
alter function public.ingest_apply_core(uuid, jsonb) set schema ci_private;
revoke execute on function ci_private.ingest_apply_core(uuid, jsonb) from public, anon, authenticated;
grant  execute on function ci_private.ingest_apply_core(uuid, jsonb) to service_role;

create function public.ingest_apply(p_owner uuid, p_payload jsonb)
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_seen bigint;
  v_now  bigint;
begin
  if p_owner is null then
    raise exception 'ingest_apply: owner is required' using errcode = '22004';
  end if;
  -- One import at a time per owner; released automatically at commit or rollback.
  perform pg_advisory_xact_lock(hashtextextended('career-intelligence:ingest:' || p_owner::text, 0));
  if jsonb_typeof(p_payload) is distinct from 'object' or not (p_payload ? 'base_runs') then
    raise exception 'ingest_apply: base_runs is required (the state the changes were computed from)'
      using errcode = '22023';
  end if;
  if jsonb_typeof(p_payload -> 'base_runs') is distinct from 'number'
     or (p_payload ->> 'base_runs') !~ '^[0-9]{1,15}$' then
    raise exception 'ingest_apply: base_runs must be a non-negative integer' using errcode = '22023';
  end if;
  v_seen := (p_payload ->> 'base_runs')::bigint;
  select count(*) into v_now from public.automation_runs where owner_id = p_owner;
  if v_now <> v_seen then
    raise exception 'ingest_apply: stale state (computed from % runs, % saved now); reload and retry',
      v_seen, v_now using errcode = '40001';
  end if;
  p_payload := p_payload - 'base_runs';
  return ci_private.ingest_apply_core(p_owner, p_payload);
end $$;

revoke execute on function public.ingest_apply(uuid, jsonb) from public, anon, authenticated;
grant  execute on function public.ingest_apply(uuid, jsonb) to service_role;

commit;

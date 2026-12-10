-- ============================================================================
-- Career Intelligence — initial schema (migration 20261210120000_init)
--
-- Status: reviewed draft, NOT yet applied. Apply only to the DEVELOPMENT project,
-- following supabase/APPLY.md, after the candidate approves.
-- Supersedes (does not modify) database/database_schema.sql.
-- Assumes Supabase: auth.users, auth.uid(), roles anon / authenticated / service_role.
-- Contains no secrets and no data.
--
-- Access model
--   * Dashboard (role "authenticated", publishable key + user session):
--       read own rows; change application stage/notes, insert own stage history,
--       toggle job favorite. Nothing else.
--   * Ingestion (secret key, server-side only: local import script now, Edge Function
--       later): bypasses RLS, so it must derive owner_id itself and never trust a payload.
--   * anon: nothing.
-- ============================================================================
begin;

-- ---------------------------------------------------------------- helpers
create or replace function public.touch_updated_at() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end $$;

-- True only when ALL five mandatory gates are present and equal "pass".
-- Missing gates, '{}', null, or any other status -> false.
create or replace function public.all_gates_pass(g jsonb) returns boolean
language sql immutable
set search_path = ''
as $$
  select coalesce(
    g ?& array['geography','language','authorization','attendance','mandatory_qualifications']
    and (select bool_and(g ->> k = 'pass')
         from unnest(array['geography','language','authorization','attendance',
                           'mandatory_qualifications']) as k),
    false)
$$;

create or replace function public.forbid_change() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  raise exception '% is append-only (% blocked)', tg_table_name, tg_op
    using errcode = 'P0001';
end $$;

-- ---------------------------------------------------------------- runs
create table public.automation_runs (
  id               uuid primary key default gen_random_uuid(),
  owner_id         uuid not null references auth.users(id),
  run_key          text not null,                 -- batch run_id (idempotency key)
  fingerprint      text not null,                 -- sha256 of canonical batch JSON
  schema_version   text not null check (schema_version in ('1.0','1.1')),
  profile_version  text not null,
  rubric_version   text not null,
  started_at       timestamptz not null,
  finished_at      timestamptz,
  ingested_at      timestamptz not null default now(),
  status           text not null check (status in ('running','success','partial','failed')),
  discovered_count integer not null check (discovered_count >= 0),
  accepted         integer not null default 0,
  new_jobs         integer not null default 0,
  duplicates       integer not null default 0,
  rejected         integer not null default 0,
  quarantined      integer not null default 0,
  agent_errors     jsonb not null default '[]'::jsonb,
  item_errors      jsonb not null default '[]'::jsonb,
  unique (owner_id, run_key),
  unique (owner_id, id),
  check (finished_at is null or finished_at >= started_at)
);

-- ---------------------------------------------------------------- jobs
create table public.jobs (
  id                    uuid primary key default gen_random_uuid(),
  owner_id              uuid not null references auth.users(id),
  canonical_url         text not null,              -- computed server-side
  original_url          text not null check (original_url ~* '^https?://'),
  ats_provider          text,
  ats_id                text,
  ats_key               text,                       -- provider|id|company, computed server-side
  company               text not null,
  company_norm          text not null,
  fuzzy_key             text not null,              -- company|title|location; flag only
  title                 text not null,
  recruiter             text,
  location              text,
  remote_scope          jsonb,
  timezone_requirement  text,
  employment_type       text,
  engagement_type       text check (engagement_type in ('employee','contractor','eor','unknown')),
  seniority             text,
  seniority_level       text check (seniority_level in
                          ('executive','vp','director','head','senior_manager','manager','lead',
                           'senior_ic','mid','junior','unknown')),
  employer_hq_country   char(2),
  employer_region       text check (employer_region in ('us','eu','uk','latam','brazil','other','unknown')),
  domestic_only         boolean,
  area                  text,
  description           text,                       -- only when terms permit storing it
  required_languages    text[] not null default '{}',
  published_date        date,
  availability          text not null default 'unknown'
                          check (availability in ('active','expired','unknown')),
  availability_evidence text,
  expired_at            timestamptz,
  first_seen_at         timestamptz not null,
  last_seen_at          timestamptz not null,
  favorite              boolean not null default false,
  possible_duplicate_of uuid[] not null default '{}',
  updated_at            timestamptz not null default now(),
  -- canonical_url is NOT unique: two requisitions can share a generic careers URL when
  -- their ATS ids differ (review finding F1). The engine decides; this index helps lookups.
  unique (owner_id, id),
  check (last_seen_at >= first_seen_at)
);
-- Dedup rule 1: an ATS key identifies one job per owner.
create unique index jobs_ats_key on public.jobs (owner_id, ats_key) where ats_key is not null;
create index jobs_canonical_url on public.jobs (owner_id, canonical_url);
create index jobs_owner_seen on public.jobs (owner_id, last_seen_at desc);
create index jobs_fuzzy on public.jobs (owner_id, fuzzy_key);
create trigger jobs_touch before update on public.jobs
  for each row execute function public.touch_updated_at();

-- ---------------------------------------------------------------- evaluations (immutable)
create table public.evaluations (
  id                    uuid primary key default gen_random_uuid(),
  owner_id              uuid not null references auth.users(id),
  job_id                uuid not null,
  run_id                uuid not null,
  seq                   bigint generated always as identity,  -- ingestion order = "latest"
  profile_version       text not null,
  rubric_version        text not null,
  config_version        text not null,
  overall_score         numeric check (overall_score between 0 and 100),  -- server-computed, exact
  reported_score        numeric,                                          -- agent value, audit only
  decision              text not null check (decision in ('qualified','review','rejected','archived')),
  reported_decision     text not null,
  reasons               jsonb not null,
  server_overrides      jsonb not null default '[]'::jsonb,
  gates                 jsonb not null,             -- agent gates with evidence
  gate_status           jsonb not null,             -- server-tightened statuses
  scores                jsonb not null,
  unknown_dimensions    text[] not null default '{}',
  not_applicable_dimensions text[] not null default '{}',
  salary                jsonb not null,             -- original disclosed/estimated payload
  pay_status            text not null check (pay_status in
                          ('meets','credible_potential','below','below_negotiable',
                           'low_confidence_estimate','estimate_below_target','unsupported','unknown')),
  pay_monthly_usd_min   numeric,
  pay_monthly_usd_max   numeric,
  gaps                  jsonb not null,
  rationale             text not null,
  evaluated_at          timestamptz not null,       -- agent-reported; NOT used for ordering
  ingested_at           timestamptz not null default now(),
  foreign key (owner_id, job_id) references public.jobs (owner_id, id),
  foreign key (owner_id, run_id) references public.automation_runs (owner_id, id),
  unique (owner_id, job_id, run_id),
  -- Defence in depth: the database itself refuses an inconsistent "qualified".
  -- The 90 threshold mirrors config minimum_match_exclusive; change both together.
  check (decision <> 'qualified' or (
    overall_score is not null and overall_score > 90
    and pay_status in ('meets','credible_potential')
    and public.all_gates_pass(gate_status)
  ))
);
create index evaluations_job_seq on public.evaluations (owner_id, job_id, seq desc);
create index evaluations_run on public.evaluations (owner_id, run_id);
create trigger evaluations_immutable before update or delete on public.evaluations
  for each row execute function public.forbid_change();

-- ---------------------------------------------------------------- sources
create table public.sources (
  id               uuid primary key default gen_random_uuid(),
  owner_id         uuid not null references auth.users(id),
  name             text not null,
  source_type      text check (source_type in
                     ('linkedin_jobs','linkedin_posts','recruiter','board','company','ats','search','manual')),
  home_url         text check (home_url ~* '^https?://'),   -- the source itself, not a listing
  last_checked_at  timestamptz,
  last_success_at  timestamptz,
  reliability_note text,
  unique (owner_id, name),
  unique (owner_id, id)
);
create table public.source_checks (
  id         uuid primary key default gen_random_uuid(),
  owner_id   uuid not null references auth.users(id),
  source_id  uuid not null,
  run_id     uuid not null,
  status     text not null check (status in ('success','partial','failed','skipped')),
  note       text,
  checked_at timestamptz not null,
  foreign key (owner_id, source_id) references public.sources (owner_id, id),
  foreign key (owner_id, run_id) references public.automation_runs (owner_id, id)
);
create index source_checks_source on public.source_checks (owner_id, source_id);
create index source_checks_run on public.source_checks (owner_id, run_id);

create table public.job_sources (
  owner_id      uuid not null references auth.users(id),
  job_id        uuid not null,
  source_id     uuid not null,
  listing_url   text not null check (listing_url ~* '^https?://'),  -- where this source showed it
  run_id        uuid not null,
  discovered_at timestamptz not null,
  primary key (owner_id, job_id, source_id, listing_url),
  foreign key (owner_id, job_id) references public.jobs (owner_id, id),
  foreign key (owner_id, source_id) references public.sources (owner_id, id),
  foreign key (owner_id, run_id) references public.automation_runs (owner_id, id)
);
create index job_sources_source on public.job_sources (owner_id, source_id);
create index job_sources_run on public.job_sources (owner_id, run_id);

-- ---------------------------------------------------------------- applications (user-owned)
create table public.applications (
  owner_id           uuid not null references auth.users(id),
  job_id             uuid not null,
  stage              text not null default 'New'
                       check (stage in ('New','Saved','Applied','Interview','Offer','Rejected','Archived')),
  stage_set_manually boolean not null default false,   -- ingestion never overrides when true
  notes              text check (length(notes) <= 2000),
  applied_at         timestamptz,
  updated_at         timestamptz not null default now(),
  primary key (owner_id, job_id),
  foreign key (owner_id, job_id) references public.jobs (owner_id, id)
);
create trigger applications_touch before update on public.applications
  for each row execute function public.touch_updated_at();

create table public.application_stage_history (
  id         uuid primary key default gen_random_uuid(),
  owner_id   uuid not null references auth.users(id),
  job_id     uuid not null,
  stage      text not null
               check (stage in ('New','Saved','Applied','Interview','Offer','Rejected','Archived')),
  changed_by text not null check (changed_by in ('user','system')),
  changed_at timestamptz not null default now(),
  foreign key (owner_id, job_id) references public.applications (owner_id, job_id)
);
create index stage_history_job on public.application_stage_history (owner_id, job_id, changed_at);
create trigger stage_history_immutable before update or delete on public.application_stage_history
  for each row execute function public.forbid_change();

-- ---------------------------------------------------------------- quarantine & audit
create table public.quarantine (
  id              uuid primary key default gen_random_uuid(),
  owner_id        uuid not null references auth.users(id),
  run_id          uuid not null,
  item            jsonb not null,
  reasons         jsonb not null,
  server_decision text,
  server_score    numeric,
  created_at      timestamptz not null default now(),
  resolved_at     timestamptz,
  foreign key (owner_id, run_id) references public.automation_runs (owner_id, id)
);
create index quarantine_run on public.quarantine (owner_id, run_id);

create table public.ingestion_audit (
  id         bigint generated always as identity primary key,
  owner_id   uuid not null references auth.users(id),
  run_key    text,
  outcome    text not null,
  detail     jsonb not null default '{}'::jsonb,   -- counts and error summaries, never secrets
  created_at timestamptz not null default now()
);
create index ingestion_audit_owner on public.ingestion_audit (owner_id, created_at desc);
create trigger audit_immutable before update or delete on public.ingestion_audit
  for each row execute function public.forbid_change();

-- ---------------------------------------------------------------- config
create table public.search_preferences (
  owner_id    uuid not null references auth.users(id),
  version     text not null,
  config      jsonb not null,
  approved_at timestamptz,
  primary key (owner_id, version)
);

-- ---------------------------------------------------------------- privileges & RLS
-- Supabase grants table privileges to anon/authenticated by default; remove them all,
-- then grant back only what the dashboard needs. RLS limits every read to own rows.
do $$
declare t text;
begin
  foreach t in array array['automation_runs','jobs','evaluations','sources','source_checks',
                           'job_sources','applications','application_stage_history',
                           'quarantine','ingestion_audit','search_preferences'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from anon, authenticated', t);
    execute format('grant select on public.%I to authenticated', t);
    execute format('create policy owner_read on public.%I for select to authenticated
                    using (owner_id = (select auth.uid()))', t);
  end loop;
end $$;

-- Application stage/notes (insert for new rows; update limited to these columns).
grant insert (owner_id, job_id, stage, stage_set_manually, notes, applied_at)
  on public.applications to authenticated;
grant update (stage, stage_set_manually, notes, applied_at) on public.applications to authenticated;
create policy owner_insert on public.applications for insert to authenticated
  with check (owner_id = (select auth.uid()));
create policy owner_update on public.applications for update to authenticated
  using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()));

-- Stage history: the user may only append their own "user" entries.
grant insert (owner_id, job_id, stage, changed_by) on public.application_stage_history to authenticated;
create policy owner_insert on public.application_stage_history for insert to authenticated
  with check (owner_id = (select auth.uid()) and changed_by = 'user');

-- Favorites: the only job column the dashboard may change.
grant update (favorite) on public.jobs to authenticated;
create policy owner_favorite on public.jobs for update to authenticated
  using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()));

-- Helper functions are not part of the public API.
revoke execute on function public.touch_updated_at() from public, anon, authenticated;
revoke execute on function public.forbid_change() from public, anon, authenticated;

commit;

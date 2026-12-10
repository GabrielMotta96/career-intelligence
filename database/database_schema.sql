-- DRAFT ONLY. Review in a development project before applying.
-- Assumes Supabase auth.users and auth.uid(). No secrets or live data.
begin;
create table public.jobs (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users(id),
 canonical_url text not null, ats_id text, title text not null, company text not null,
 location text, employment_type text, seniority text, area text, description text,
 published_date date, discovered_at timestamptz not null default now(),
 availability text not null default 'unknown' check (availability in ('active','expired','unknown')),
 updated_at timestamptz not null default now(), unique(owner_id,canonical_url), unique(owner_id,id)
);
create table public.automation_runs (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users(id),
 run_key text not null, started_at timestamptz not null, finished_at timestamptz,
 status text not null check(status in ('running','success','partial','failed')),
 summary jsonb not null default '{}'::jsonb, unique(owner_id,run_key), unique(owner_id,id)
);
create table public.evaluations (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users(id),
 job_id uuid not null, run_id uuid not null, profile_version text not null, rubric_version text not null,
 overall_score numeric check(overall_score between 0 and 100),
 decision text not null check(decision in ('qualified','review','rejected','archived')),
 gates jsonb not null, scores jsonb not null, salary jsonb not null, gaps jsonb not null,
 rationale text not null, evaluated_at timestamptz not null,
 foreign key(owner_id,job_id) references public.jobs(owner_id,id),
 foreign key(owner_id,run_id) references public.automation_runs(owner_id,id),
 unique(owner_id,job_id,run_id),
 check(decision <> 'qualified' or (overall_score is not null and overall_score > 90))
);
create table public.sources (
 id uuid primary key default gen_random_uuid(), owner_id uuid not null references auth.users(id),
 name text not null, url text not null, source_type text not null, last_checked_at timestamptz,
 reliability_note text, unique(owner_id,url), unique(owner_id,id)
);
create table public.job_sources (
 owner_id uuid not null references auth.users(id), job_id uuid not null, source_id uuid not null,
 discovery_url text not null, discovered_at timestamptz not null default now(),
 primary key(owner_id,job_id,source_id,discovery_url),
 foreign key(owner_id,job_id) references public.jobs(owner_id,id),
 foreign key(owner_id,source_id) references public.sources(owner_id,id)
);
create table public.applications (
 owner_id uuid not null references auth.users(id), job_id uuid not null,
 stage text not null default 'New' check(stage in ('New','Saved','Applied','Interview','Offer','Rejected','Archived')),
 notes text, updated_at timestamptz not null default now(), applied_at timestamptz,
 primary key(owner_id,job_id), foreign key(owner_id,job_id) references public.jobs(owner_id,id)
);
create table public.search_preferences (
 owner_id uuid not null references auth.users(id), version text not null, config jsonb not null,
 approved_at timestamptz, primary key(owner_id,version)
);
create index evaluations_job_time on public.evaluations(owner_id,job_id,evaluated_at desc);
create index jobs_owner_date on public.jobs(owner_id,discovered_at desc);
-- Dashboard user reads own data. Writes to discovery tables only through restricted
-- server ingestion, not via generic authenticated client. Server must verify owner
-- and never accept owner_id from untrusted payload. Service role bypasses RLS: keep private.
do $$ declare t text; begin
 foreach t in array array['jobs','automation_runs','evaluations','sources','job_sources','applications','search_preferences'] loop
  execute format('alter table public.%I enable row level security',t);
  execute format('revoke all on public.%I from anon, authenticated',t);
  execute format('grant select on public.%I to authenticated',t);
  execute format('create policy owner_read on public.%I for select to authenticated using (owner_id = (select auth.uid()))',t);
 end loop;
end $$;
-- Only user-owned application status may be modified by dashboard.
grant insert, update on public.applications to authenticated;
create policy owner_insert on public.applications for insert to authenticated with check(owner_id=(select auth.uid()));
create policy owner_update on public.applications for update to authenticated using(owner_id=(select auth.uid())) with check(owner_id=(select auth.uid()));
-- Mandatory next steps: validate all gates and compensation server-side, establish
-- immutable evaluation history, restrict ingestion token, test RLS with two users,
-- add retention/backup and source run metrics. Do not expose service-role key.
commit;

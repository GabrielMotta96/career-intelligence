# Implementation plan — proposed, for Claude Code refinement

1. Inspect repository; validate profile against current resume, resolve geography ambiguity and confirm pay rules. Review docs and note decisions. No external calls.
2. Build pure Python validation/scoring/deduplication modules, sample batch, mock dashboard and automated tests. Establish dependency versions, formatting and linting. No live data.
3. Review SQL draft; candidate creates Supabase project and authorizes migration. Configure owner authentication, RLS and least privilege. Test isolated dev data; verify cross-user denial. Keep secrets outside git.
4. Connect dashboard to Supabase via authenticated user session. Test filters, status persistence, source analytics, safe links, exports. Manual JSON import first; no automatic external writes.
5. Implement restricted ingestion API or remote MCP compatible with current Cowork capabilities. Authenticate, validate, deduplicate, audit, return actual persistence result. Verify remote access to approved profile. Test retry, idempotency, malformed payload and partial failure. Use development data first.
6. Manual Cowork dry run on 10–20 real jobs; compare scores with human/GPT and adjust rubric only with approval. Validate source access, not every site is guaranteed. Test ingestion end to end.
7. Optional private Streamlit deployment from private GitHub repository. Verify app authentication independently of repo privacy. Check quotas, costs, sleep/availability and backup options.
8. Test remote scheduled execution with PC off and inspect database and run logs afterward. Obtain approval, then configure weekday 08:00 Sao_Paulo schedule. Start conservatively; monitor failures and source yield.
9. Later: alerts, CV generation after approval, optional second evaluator, broader source integrations. Not MVP.

Each milestone requires a working demo, tests, updated README, limitations and explicit authorization for external actions. Current status: documentation starter only.

---

## Status / decisions log

- **2026-12-10, milestone 1 done:**
  - Documents, CV and context reviewed, and inconsistencies listed.
  - Six decisions approved (see README "Architecture review & decisions").
  - Python 3.12.10 installed via winget; local git initialised, no remote.
- **2026-12-10, milestone 2 done (local mock MVP):**
  - Engine, dashboard, fictional samples and schema 1.1 built.
  - SQL draft revised as `database/migrations/0001_init.sql` (not executed).
  - Results: 104 tests pass; ruff clean; seeding twice is idempotent; dashboard verified on 127.0.0.1.
- **Open before milestone 3 (candidate):**
  - Resolve the CV vs. `professional_context.md` discrepancies.
  - Decide where the redacted remote profile will live.
  - Approve creating a Supabase dev project.
- **Next (milestone 3, needs explicit approval):**
  - Review `0001_init.sql`.
  - Candidate creates the Supabase dev project; apply the migration there.
  - Two-user RLS tests; restricted ingestion role.
  - Replace `Repository` with a Supabase-backed implementation that keeps the same interface.
- **2026-12-10, milestone 2 review round:**
  - Independent review: 15 issues confirmed and fixed, plus 2 nits; 27 regression tests added (131 total).
  - Candidate interim profile rulings recorded privately in `profile/`; resume renamed to `profile/resume.pdf`.
  - Candidate name removed from tracked files.
  - Cowork cloud scheduling confirmed in the official docs. The PC-off test remains a mandatory acceptance criterion for step 8.
  - `cowork_prompt.md` now carries the engine's export contract.
  - First local commit made, with no remote.
- **Clarification for step 5:**
  - The Cowork integration must be a **remote** connector, because cloud runs cannot reach local MCP servers or folders.
  - The profile given to Cowork must be a redacted text version stored in the Claude account or served by `get_config`.
- **2026-12-10, milestone 3 step 2 (local only):**
  - Migration moved to `supabase/migrations/20261210120000_init.sql` and hardened:
    - functions use a fixed `search_path`;
    - no `force` RLS;
    - canonical URL no longer unique (review finding F1); unique `ats_key` instead;
    - `seq` column for ingestion order;
    - new pay statuses and seniority levels;
    - foreign-key indexes;
    - column-level grants for inserts.
  - Two-user access test added (`supabase/tests/access_test.sql`, 24 checks, rolls itself back).
  - Verified on a local throwaway PostgreSQL that mimics Supabase. Five deliberately broken setups were all detected.
  - Next: the candidate applies both files in the dev project per `supabase/APPLY.md`.
- **2026-12-10, milestone 3 step 3 (built and tested offline, not yet applied):**
  - Migration 1 and the 24-check access test were applied and passed in the Supabase dev project (by the candidate).
  - New migration `20261210180000_ingest_functions.sql`:
    - `ingest_apply` saves one batch in one transaction; executable by `service_role` only;
    - `set_application_stage` is the dashboard stage change, run as the user.
    - Plus `supabase/tests/ingest_test.sql` (15 checks, rolls itself back) and the dev-only `supabase/dev/reset_dev_data.sql`.
  - `CI_BACKEND` switch:
    - the dashboard signs in with Supabase Auth and uses the publishable key + user session only;
    - `scripts/import_batch.py` uses the secret key and has a `--dry-run` mode.
  - Dependency: `httpx==0.28.1` instead of the official SDK, for header correctness with the new keys.
  - Verified against local Postgres (32 checks, 3 mutations caught); 159 unit tests.
  - Next, the candidate follows `supabase/APPLY.md` sections 4–6. Section 7 (first data write: fictional samples) needs explicit approval.
- **2026-12-10, migration 2 applied; the ingest test failed in the dev project with `permission denied for table automation_runs`:**
  - Cause: `service_role` gets no automatic table privileges in this project, and the local stub had wrongly granted them.
  - Fixed in a new migration, `20261210190000_service_role_grants.sql`: select and insert on the 10 job tables; update only on jobs, sources and applications; no delete.
  - The test gained check `I0` (exact privileges). The local stub is now strict, and the failure was reproduced locally before the fix.
- **2026-12-10, grants applied:**
  - The ingest test then failed `I0`: `service_role` has more privileges than needed.
  - A permission query showed the project's defaults: TRUNCATE, REFERENCES and TRIGGER on every new table.
  - New migration `20261210200000_service_role_least_privilege.sql` revokes them; `I0` now checks all 11 tables.
  - The local stub mirrors these defaults: all checks pass with migration 4, and `I0` lists the extras without it.
  - The read-only dry run against the dev project worked: the samples would save 21 jobs; `batch_invalid` would save only its audit record.
- **2026-12-10, dev project verified:** migration 4 applied; `ingest_test.sql` passed (ALL 16) on the real dev project. Next: first data write (fictional samples, `APPLY.md` section 7) after the candidate approves.
- **2026-12-10, first data write (approved by the candidate):**
  - Fictional samples imported into the dev project: 18 jobs, 1 quarantined, `batch_invalid` audited.
  - Re-running the import is a no-op (`replayed`).
  - The dashboard shows them after Supabase sign-in, matching the local engine's numbers.
- **2026-12-10, backup and public repository (approved by the candidate):**
  - Added `scripts/backup_supabase.py` (read-only, local, git-ignored output); first backup taken.
  - Public repository prepared:
    - salary target replaced by an illustrative value in the example config, and redacted in `PROJECT_SPEC.md`; the original is kept privately in `profile/_backup/`;
    - recruiter-facing intro added to `README.md`;
    - fresh single-commit history, with the old history kept local on branch `private-history`.
- **2026-12-10, end-to-end validation (Supabase dev project):**
  - Scope approved by the candidate: two throwaway test users with fictional data; owner rows untouched (verified by counts).
  - Read-only checks 18/18; live end to end 76/76.
  - Independent review: no critical issues. 9 findings fixed with regression tests: last_seen going backwards, float counts, the example-config fallback, the dashboard loading the secret key, re-posted jobs staying archived, paging, sign-out on network errors, Markdown in run errors, and empty source type.
  - Re-run after the fixes: 75/76, where the only failure was a check that assumed an empty test account, plus 8/8 on cross-user isolation. 178 tests pass.
  - Open: backup consistency/restore, Cowork remote endpoint (Edge Function MCP; Python-vs-TypeScript engine decision), PC-off test.
- **2026-12-10, milestone 4 preparation (local only; candidate approved commit and push of the validated work):**
  - Pushed the validated improvements to public `main` (privacy scan of all files and history: clean).
  - **Backups:** consistent (watermark re-read), complete (all columns, exact decimals), verified (SHA-256 per table and file, references); restore SQL generator that never overwrites. 23 local checks; a dev backup restored identically.
  - **Concurrency:** a duplicate job and a lost update were reproduced locally. Proposed migration `20261211090000_ingest_serialization.sql` (per-owner lock + stale-state refusal) is written, tested and reversible, and **not applied**. The importer sends `base_runs` and retries; state loading is consistent.
  - **Conformance fixture** for any second engine, with a drift test.
  - **Redacted remote profile:** drafted privately; new open profile items 15–22.
  - **Plan:** `docs/COWORK_INTEGRATION_PLAN.md`. Recommendation: option B (Edge Function MCP, TypeScript), behind the conformance gate.
  - Open owner decisions listed there.

- **2026-12-11, option B built (local only; nothing deployed, applied, uploaded or scheduled):**
  - **TypeScript engine:** a port of the Python rules for the Edge Function, with exact decimals and exact ports of Python's JSON, URL and Unicode behaviour.
  - **Connector:** `ci-connector`, a restricted MCP server with 3 tools.
  - **Migrations:** migration 6 `20261211100000_connector.sql` with rollback. Migration 5 now **requires** `base_runs`.
  - **Approved rules implemented:** newest verified sighting wins (also inside one batch); nationality never affects the score; strictly above 90; languages limited to en, pt and es. The production pay target comes only from the approved private configuration, never from the public example.
  - **Independent security and QA reviews:** about 9,700 differential ingest calls and 45,800 function cases. Every confirmed finding was fixed in both engines, with regression tests and conformance cases. List: `docs/COWORK_INTEGRATION_PLAN.md` section 15.
  - **Backups:** format 3 (preferences checksum); a paging guard; restore under the import lock; identifiers re-issued in order.
  - **Tests:** Python 268; TypeScript 116 (conformance 92, connector 23, real-SQL integration 13 steps); SQL 16/24/8/16; rollback verified. Measured CPU: about 70 ms per 30-job import into 5,000 jobs.
  - **Next:** owner approvals at the deployment checkpoint (`docs/DEPLOYMENT_CHECKPOINT.md`).
- **2026-12-11 — migration 7 (write-privilege hardening), local only:** `service_role` becomes SELECT-only on the 10 tables; imports run through the `SECURITY DEFINER` `ingest_apply`. SQL 10/16/24/8/16, integration 13 steps, backup e2e and rollback verified locally. Not applied live (`supabase/APPLY.md` section 12).
- **2026-12-11 — `ci-connector` deployed to the dev project (fictional test owner).** Migrations 5–7 live. Live acceptance PASS: auth 401, Origin 403, batch array 400, 3 tools, approved-config gate, version mismatch refused, ingest saved, replay is a no-op, conflicting `run_id` refused, lookup found afterwards. Real owner's rows are SHA-256-identical before and after. Detail: `docs/DEPLOYMENT_CHECKPOINT.md` progress log. Not cloud-ready: the Cowork connector (step 9) and the computer-off test remain, each needing approval.

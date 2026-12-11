# Career Intelligence

## About this repository

**A personal job-intelligence app, built with [Claude Code](https://claude.com/claude-code) as the engineering partner.**
- An AI agent (Claude Cowork) searches for international remote roles open to candidates in Brazil, and exports each find as a structured batch.
- This app re-validates and re-scores every batch on the server, deduplicates jobs across sources, and stores them in Supabase (PostgreSQL).
- A Streamlit dashboard shows the results, with a review queue and an application tracker.

**How it was built.** Claude Code worked in reviewed milestones:
- It read the spec, ran an architecture review and proposed a plan before writing any code.
- It built against fictional mock data first.
- An independent review agent checked the code; the confirmed findings were fixed with regression tests.
- Nothing external (accounts, deployments, schedules) was activated without explicit approval. The decision log is in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

**Engineering highlights**
- **Server-side recomputation:** exact Decimal scoring with a strict >90 threshold, gate logic, and compensation normalisation with FX provenance. Agent results that disagree with the server are quarantined, not trusted.
- **Safe ingestion:** idempotent `run_id`, and each batch saved in one database transaction (all-or-nothing). Evaluations are append-only. A stage the user set by hand is never overwritten on rediscovery.
- **Security:**
  - Row Level Security on every table.
  - The dashboard uses only the publishable key plus the user's session.
  - The secret key never leaves the import script, and its database role holds only the privileges the import needs.
  - Untrusted job content is sanitised, with URL validation and CSV formula neutralisation.
- **Testing:**
  - 178 offline unit and integration tests.
  - Two self-rolling-back SQL test suites (24 access checks, 16 ingestion checks), run on the real Supabase project.
  - An end-to-end run against a local PostgreSQL that mimics Supabase's roles.
  - Mutation checks proving that the tests catch deliberately broken rules.
  - A live end-to-end validation on the Supabase project (76 checks). It covers import, the dashboard, persistence across sessions, failure handling and cross-user isolation, using fictional data under throwaway test users. An independent review of that run found 9 issues; all were fixed, each with a regression test (see "Validation" below).

**Status:** the dashboard and the import are verified end to end against a Supabase development project with fictional data.

**Not operational yet:** the Claude Cowork automation. The remote ingestion connector and a scheduled run with the computer switched off are the next milestones.

**Privacy:** the candidate's resume, profile, preferences, keys and data are kept out of this repository (see `.gitignore`). Values in `config/preferences.example.json` are illustrative, and all sample employers are fictional.

**Try it with mock data** (Python 3.12, Windows):
```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python scripts\seed_mock.py
.venv\Scripts\streamlit run dashboard\app.py
.venv\Scripts\python -m pytest
```

---

*The original project brief follows, kept as written.*

Private starter kit for the candidate (the application owner). Documentation only: dashboard, ingestion endpoint, database and scheduling are not deployed. No external account has been created or connected.

## Start here (Windows / VS Code)
1. Extract ZIP into a private folder. Open the Career Intelligence folder using File > Open Folder in VS Code.
2. Add your current CV as `profile/resume.pdf` (not supplied). Review `profile/professional_context.md`, especially dates, credentials, metrics and geography. Do not publish personal profile data.
3. Open Claude Code in this folder. Paste `START_HERE.md` prompt. Ask it to inspect and plan before making live changes.
4. Follow IMPLEMENTATION_PLAN.md. Start with mock data, then create Supabase only when ready; use the SQL draft after review. Never paste secrets into chat or commit them.
5. Run manual Cowork test using automations/cowork_prompt.md once profile and rules are available. Schedule only after remote integration and PC-off testing.

## Contents
- `profile/`: private candidate context, search preferences, evaluation rubric; CV supplied by user.
- `automations/`: Cowork instructions and JSON batch schema.
- `database/`: draft PostgreSQL schema, not executed.
- `dashboard/`, `data/`, `tests/`: scaffold for implementation; no working application yet.
- `CLAUDE.md`, `PROJECT_SPEC.md`, `IMPLEMENTATION_PLAN.md`: engineering instructions and requirements.
- `.gitignore`, `.env.example`: safety scaffolding. Verify git status before first commit, even with a private repo.

## Decisions to validate
08:00 weekdays and per-run limits are proposed defaults. Target compensation is a priority with credible potential accepted, not an invented salary. Brazil must be allowed; domestic-only employers are routed to review until candidate confirms exclusion. Profile is based on prior reported information, not direct CV inspection. Sources are seed candidates, not verified live coverage. Verify current provider docs, plan quotas, remote connector support and privacy before deployment.

---

## Status — Milestone 2: local mock-data MVP (2026-12-10)

Everything above this line is the original starter text, kept unchanged. This section records what was actually built.

**What runs today:** a local Streamlit dashboard and a pure-Python engine (validation, scoring, gates, compensation, deduplication, ingestion), using **fictional mock data only**. No Supabase, GitHub remote, Cowork connector, deployment, schedule or paid service is connected. Git is initialised locally with no remote.

### Running locally (Windows / PowerShell)
```powershell
py -3.12 -m venv .venv                      # once (Python 3.12 is required)
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python scripts\seed_mock.py   # load fictional samples (safe to re-run; --reset to start over)
.venv\Scripts\streamlit run dashboard\app.py   # opens on http://127.0.0.1:8501 (localhost only)
.venv\Scripts\python -m pytest              # 160 tests (no network, fakes only)
.venv\Scripts\ruff check .
```
`CI_STORE_PATH` overrides the store file (default `data/local_store.json`, gitignored). `CI_PREFERENCES_PATH` can point to your private `profile/search_preferences.json`. By default the non-private `config/preferences.example.json` is used (same weights and threshold; its salary target is an illustrative value). `scripts/import_batch.py` refuses to write real batches with the example file.

### Layout
| Path | Purpose |
|---|---|
| `career_intel/` | `validation` (JSON Schema + cross-field checks), `scoring` (exact Decimal, strict >90), `compensation` (monthly USD normalisation), `decision` (server-side verdict), `dedup` (canonical URL, ATS key), `ranking`, `sanitize`, `repository` (local store with Supabase-like rules), `ingest` (idempotent pipeline), `views` (dashboard projections), `mock` (fictional builders) |
| `dashboard/app.py` | Overview, Jobs, Job detail, Review queue, Applications, Source intelligence, Import / Export |
| `samples/` | Fictional batches: `batch_mock_001.json`, `batch_mock_002.json` (rediscovery), `batch_invalid.json`. Regenerate with `scripts/generate_samples.py` |
| `automations/job_batch.schema.v1_1.json` | Schema 1.1 (additive). The original 1.0 file is unchanged and 1.0 batches are still accepted |
| `supabase/migrations/20261210120000_init.sql` | Postgres/Supabase schema with RLS (moved from `database/migrations/0001_init.sql`). Applied to the Supabase **dev** project on 2026-12-10, access test passed there. The original `database/database_schema.sql` is unchanged |
| `supabase/migrations/20261210180000_ingest_functions.sql` | `ingest_apply` (one batch = one transaction; secret key only) and `set_application_stage` (dashboard, runs as the signed-in user) |
| `supabase/migrations/20261210190000_service_role_grants.sql` | Explicit, minimal table privileges for `service_role` (the dev project does not grant them automatically) |
| `supabase/migrations/20261210200000_service_role_least_privilege.sql` | Removes the TRUNCATE/REFERENCES/TRIGGER the dev project gives `service_role` on new tables (TRUNCATE would bypass the append-only triggers) |
| `supabase/tests/ingest_test.sql`, `supabase/dev/reset_dev_data.sql` | Self-rolling-back ingestion test (16 checks); dev-only destructive reset |
| `career_intel/supabase_client.py`, `career_intel/supabase_store.py`, `scripts/import_batch.py` | Supabase Auth/Data API client, Supabase-backed repository, and the import script |
| `supabase/tests/access_test.sql`, `supabase/APPLY.md` | Self-rolling-back two-user access test (24 checks) and step-by-step instructions for the SQL Editor |
| `config/preferences.example.json` | Non-private example configuration |

### Architecture review & decisions (approved by candidate, 2026-12-10)
1. **Schema 1.1** adds optional fields: `employer_hq_country`, `employer_region`, `domestic_only`, `remote_scope`, `timezone_requirement`, `engagement_type`, `ats_provider` and `seniority_level`; a per-dimension `not_applicable` flag; and salary `fx_rate`, `fx_rate_date`, `variable_amount`, `negotiable_evidence`, plus the `day`/`week` periods.
2. **Brazilian domestic-only employers** can qualify, but rank below international employers. This supersedes the starter's "route domestic-only employers to review" default above.
3. **Estimated pay** that meets the target qualifies only with medium or high confidence and recorded evidence. Low or unknown confidence goes to review.
4. **US/EU/UK employer preference** affects ranking only, never the fit score. Ranking order: seniority → employer region → fit → pay confidence → recency.
5. Mock data uses **fictional employers** and reserved `example.*` domains only.
6. Local `git init` only; nothing is pushed.

**Server-side rules as implemented** (updated after the independent review; full agent contract in `automations/cowork_prompt.md`)
- **Score:** `sum(score×weight)/sum(applicable weights)` in exact decimals.
  - Only `tools` and `education` (15% of weight) may be `not_applicable`, with a real explanation. The flag on any other dimension is rejected by validation and scored as 0 by the engine.
  - A null score without the flag counts as 0.
  - A score above 0 with no evidence reference is "unsupported".
  - Both cases send the job to review.
- **Threshold and display:** the score must be **strictly** above 90. Display truncates and never rounds up. Just above 90, extra decimals are shown, so a qualifying 90.0005 reads "90.0005", not "90.00".
- **Gates:**
  - `pass`/`fail` needs a non-blank evidence quote or a source URL.
  - The server only ever tightens a gate. Geography fails for a country list without BR, or for a domestic-only employer outside Brazil. It goes to review when the remote scope is missing or unknown.
  - Language fails if any mandatory language is outside en/pt/es (labels like "English (C1)" are understood); unrecognised labels go to review.
- **Pay:**
  - Disclosed pay needs a quote or a source URL.
  - Estimates need medium/high confidence, a quote and a source URL. An estimate below target goes to review.
  - Non-USD pay needs `fx_rate`, `fx_rate_source` and `fx_rate_date`. Agent-supplied USD figures are never trusted.
- **Decision precedence:**
  1. Expired → archived
  2. Any failed gate → rejected
  3. Score ≤ 90 → rejected
  4. Confirmed pay below target, without documented flexibility → rejected
  5. Unknown gate, availability not active, unclear/unsupported pay, or a score without evidence → review
  6. Otherwise → qualified
- **Conflicts:** if the agent's score differs by more than 0.01, or its decision differs, the item is **quarantined** and not stored as a job.
- **Deduplication:**
  - Match on (ATS provider, ATS id, normalised company), then on canonical URL.
  - Two jobs with the same URL but different ATS ids are never merged.
  - Only known tracking parameters are stripped (`utm_*`, `gh_src`, `fbclid`, …). Hash routes (`#/job/1`) are kept.
  - The same company, title and location is only *flagged* as a possible duplicate, never merged.
- **History and status:**
  - Evaluations are append-only; "latest" means latest ingested.
  - A stage you change by hand is never overwritten. Editing notes alone does not lock the stage.
  - An expired job stays expired on an "unknown" rediscovery. A previously active job reported "unknown" goes to review.
- **Idempotency:**
  - Re-sending a `run_id` replays the stored result.
  - The same `run_id` with different content is refused, even if the first attempt failed. A corrected batch needs a new `run_id`.
  - A failed item rolls back both the store and the run counters.
- **Untrusted content:**
  - Job text is shown as plain text.
  - Links must be http(s) with a host and no credentials.
  - CSV export neutralises spreadsheet formulas; JSON export is unescaped.
- **Ranking:** seniority (Executive → VP → Director → Head → Senior Manager → Manager → Lead → senior IC), then employer region (US/EU/UK first, Brazil-domestic last), then fit, pay confidence and recency. Undated jobs come last.

**Issues found in the original drafts** (fixed in the new files, originals untouched):
- The batch has no canonical URL, and the SQL had no uniqueness on the ATS key.
- Evaluations could be modified.
- The database's check for "qualified" ignored gates and pay.
- Missing: recruiter, required languages, first/last seen, expiry, favorites, manual-stage flag, stage history, quarantine and audit tables.
- A null score was ambiguous (unknown vs. not applicable).
- There was no field for the FX rate or its date.
- The ATS id was not scoped to its provider.
- "Rejected" (evaluator) clashed with "Rejected" (employer) in the UI; the evaluator's verdict is now labelled "Not a fit".
- Python `jsonschema` does not enforce `uri`/`date-time` formats without a format checker; one is now enabled.

### Independent code review (2026-12-10)
A separate review agent examined the whole MVP. Confirmed and fixed, each with a regression test in `tests/test_review_regressions.py`:
- Same-URL jobs with different ATS ids were merged.
- Unsourced FX rates, and agent-supplied USD figures, were trusted.
- Empty or blank evidence could still qualify a job.
- `not_applicable` could inflate the score.
- A domestic-only employer outside Brazil passed geography.
- Agent timestamps decided which evaluation was the latest.
- The dashboard age filter dropped jobs seen today.
- Run counters were not rolled back with a failed item.
- Over-eager URL canonicalisation merged distinct jobs.
- SQL `all_gates_pass` accepted missing gates.
- Labels like "English (C1)" were rejected.
- Stale "active" status carried over.
- Editing notes locked the stage.
- Undated jobs ranked as newest.
- Scores just above 90 displayed as "90.00".

### Known limitations
- `run_id` reuse is refused even after a failed run, by design (idempotency key). Cowork must mint a new `run_id` for a corrected batch.
- The local store is single-writer: concurrent writers can lose an update. `os.replace` is retried on Windows locks. Supabase replaces this in milestone 4.
- `seniority_priority` in the preferences file is documentation only; ranking tiers are fixed in `career_intel/ranking.py`.
- Single local JSON store; no authentication. It is safe only because it binds to 127.0.0.1 and holds fictional data. Do not put real data in it and expose it.
- The migration and the 24-check access test pass on a local Postgres that mimics Supabase (roles, default grants, `auth.uid()`). They still have to be run on the real Supabase project (see `supabase/APPLY.md`).
- Mock scores are synthetic. The rubric has not been calibrated against real jobs (milestone 6).
- Profile discrepancies between the CV and `professional_context.md` are partly resolved by interim rulings. The open items are tracked in the private, gitignored `profile/PROFILE_VALIDATION_CHECKLIST.md` and must be closed before the first real discovery run.
- A PC-off scheduled run has not been tested yet. It remains a **mandatory acceptance criterion** (see "Cowork cloud execution" below).

### Cowork cloud execution (official docs checked 2026-12-10)
Sources: Anthropic Help Center, "Schedule recurring tasks in Claude Cowork" (article 13854387) and "Use Claude Cowork on web, desktop and mobile" (article 15520349), both marked "updated this week" when read.

| Docs say | Consequence for this project |
|---|---|
| Scheduled tasks run remotely, even when the computer is asleep or Claude Desktop is closed. Available on all paid plans. Cadences: hourly, daily, weekly, weekdays or manual. | The earlier assumption that "Cowork schedules may need the PC on" is **withdrawn**. The weekday 08:00 America/Sao_Paulo plan is feasible. The docs do not state timezone or missed-run behaviour, so verify both in the app. |
| Local folders are reachable only through the desktop app while it is open. Choosing a folder turns on "Require this computer". | A cloud run **must not depend on local files**. The approved, **redacted** profile and rules must come from files saved to the Claude account, or from the restricted remote connector (`get_config`). The full resume (contact data, birth date, photo) is never uploaded. |
| Remote connectors and plugins work in scheduled tasks. Local MCP servers work only through the desktop app. Connectors set to "Always ask" may make a task wait or finish without the tool. | Ingestion must be a **remote** MCP connector (or HTTPS endpoint) with only the restricted tools. Its tool permission must allow unattended use, with server-side validation as the safety net. |
| Driving a browser still needs the desktop app open; web research is listed as a scheduled-task use. | Discovery must rely on web search/fetch, not browser automation. Report sources that need a browser or login as `skipped`. |

The **PC-off integration test stays mandatory** before enabling the schedule. With the computer off, a scheduled run must:
1. read the approved remote profile;
2. reach the remote connector;
3. persist at least one real record, confirmed in the dashboard and the run log.
- `pydantic` was planned but not needed; plain dicts validated by JSON Schema are used.

## Status — Milestone 3 step 3: Supabase backend (2026-12-10, built and tested offline)

**How it works**
- **Switch:** `CI_BACKEND=local` (default) or `supabase`, set in `.env`.
- **Dashboard** (`CI_BACKEND=supabase`):
  - Asks you to sign in (Supabase Auth, email + password).
  - Then reads your rows with the **publishable key + your session**, so RLS applies to every read and write.
  - Favorite toggles and stage changes are written straight to the database.
  - It never reads the secret key and cannot import batches.
- **Import** (`scripts/import_batch.py`, secret key, this computer only):
  - Loads your current rows and runs the **same engine** as the local store: validation, server re-scoring, deduplication, quarantine, idempotent `run_id`.
  - Sends the resulting changes to `ingest_apply`, which saves the whole batch in **one transaction**.
  - `--dry-run` reads and writes nothing.
- **Defence in depth in SQL:**
  - A manually set stage is never overwritten.
  - Favorites and `first_seen_at` are never touched by ingestion, and `last_seen_at` never moves backwards.
  - Another owner's job id is refused.
  - Only `service_role` can execute `ingest_apply`.

**Decisions**
- **httpx client instead of the official `supabase` SDK.**
  - Supabase's API-key guide says `sb_publishable_`/`sb_secret_` keys go only on the `apikey` header. The Python SDK sends the key as a Bearer token whenever no user is signed in.
  - A ~150-line client puts each credential where the docs say. It needs 2 packages (httpx, httpcore) instead of ~25.
- **Per-batch, not per-item, atomicity in the database.** Item-level problems (invalid, conflicting) are still isolated by the engine before saving. A database-level error refuses the whole batch, and nothing partial is written.
- **Whole-state load.** The dashboard reloads all your rows on each interaction, and the import script loads them once per batch. This is simple and correct at MVP scale (hundreds of jobs).

**Verified offline** (throwaway local Postgres with Supabase roles, both migrations, the real engine; 32 checks):
- Identical results to the local store.
- Replays, manual-stage preservation, all-or-nothing batches, access control.
- Both SQL tests pass.
- Three deliberately broken function versions were each caught.

28 new unit tests (fakes, no network) pin the client and repository contracts:
- keys only on `apikey`, never in errors or URLs;
- paging;
- sign-in;
- the import diff;
- the dashboard sign-in gate;
- the dashboard never referencing the secret key.

**Known limitations (step 3)**
- **One import at a time.** Two simultaneous imports could each create the same job without an ATS id: the database only enforces uniqueness for ATS keys.
- **Sessions live only in the dashboard's memory.** Reloading the browser tab or restarting the dashboard asks you to sign in again. Access tokens refresh automatically while the tab is open.
- **Each dashboard interaction makes ~10 small requests** to the Supabase region (East US). Expect about 1–2 s per click from Brazil.
- **Free-plan projects pause after 7 days without use and have no backups.** This is development only: no real job data until the backup/plan decision is made.
- **Done on the real dev project (2026-12-10):** migrations 2–4 applied, `ingest_test.sql` passed (16/16), read-only dry run OK. Fictional samples imported with the candidate's approval (18 jobs: 8 qualified, 4 review, 5 not a fit, 1 archived; 1 quarantined; re-import is a no-op) and shown in the dashboard after Supabase sign-in.
- **Lesson from the first real run:** the local test environment had assumed Supabase's automatic grants to `service_role`, which the dev project does not have, so the ingest test failed there with `permission denied`. A permission query on the real project then showed that new tables give the API roles only TRUNCATE, REFERENCES and TRIGGER, and those are revoked from `service_role` by migration 4. The local stub now reproduces exactly these defaults, and every privilege is explicit in the migrations.

### Backups and publication (2026-12-10)
- **Backups:** `scripts/backup_supabase.py` copies all of the owner's Supabase rows into a dated JSON file in the git-ignored `backups/` folder. It is read-only, and the free plan has no Supabase-side backups. *Update (later on 2026-12-10): backups are now consistent, verified and restorable. See "Milestone 4 preparation" below and `docs/BACKUP_AND_RECOVERY.md`.*
- **Published as a public portfolio repository with a fresh single-commit history.**
  - The example salary target was changed to an illustrative value (3,500), and the spec now refers to a private target. The samples and their outcomes are unchanged.
  - The earlier private history is kept only locally, on the `private-history` branch, which is never pushed.


## Validation — Supabase end to end (2026-12-10)
The dashboard was checked against the real Supabase dev project, not assumed. Test data was fictional and confined to two throwaway test users (`tester-a` / `tester-b @example.invalid`, random passwords never displayed). The owner's rows were only counted, before and after every run, and are unchanged.

| Area | Result |
|---|---|
| Connection and schema (read-only): Data API, all 10 tables and every column the app reads, both functions exposed, anonymous access refused | PASS (18/18) |
| End to end on the live project: CLI import → database → dashboard sign-in → all 7 pages → favorite/stage changes → new session → second batch → replay, corrupted batch, outage, cross-user attacks | PASS (76/76 first run; re-run after fixes 75/76, where the 1 failure was the check's own empty-account assumption; replaced by a separate isolation check, 8/8) |
| Business rules on live data: strict >90, gates, pay target from the private preferences, estimate confidence, expired → archived, ranking, employer region never changes the score | PASS |
| Local Postgres replica (migrations + SQL tests + Python round trip) | PASS (32 checks) |
| Unit and integration tests / lint / dependency check | PASS (178 tests, `ruff` clean, `pip check` clean) |
| Claude Cowork writing remotely with the PC off | NOT TESTED; no remote endpoint exists yet |

**Fixed during validation** (each has a regression test in `tests/test_review_round2.py`):
- An older rediscovery moved `last_seen_at` backwards, and the database then refused the whole batch.
- A float `discovered_count` (e.g. `5.0`) was refused by the database.
- Without `CI_PREFERENCES_PATH` the importer silently used the example salary target; it now refuses to write real batches with the example file. A relative `CI_PREFERENCES_PATH` now resolves from the project folder. Non-USD targets and thresholds below 90 are refused.
- The dashboard loaded every `.env` value into its process, including the secret key; it now loads only an allow-list.
- A job that was re-posted after expiring stayed Archived; it now returns to New unless the user set the stage.
- Paging could stop early if the server returns fewer rows than requested; it now uses the exact total.
- A network blip during token refresh signed the user out; only a refused refresh does now.
- Agent run errors were rendered as Markdown; they are now escaped.
- A source first seen in a source check kept an empty type.

**Remaining limitations found by the review:**
- ~~The backup reads tables one by one, and it is not a complete restore file.~~ Resolved; see "Milestone 4 preparation" below.
- The >90 threshold is also enforced by a check constraint on `evaluations` (a `qualified` evaluation needs a score above 90). This is why preferences may not lower it.
- The database accepts any well-formed `last_seen_at`; protection against moving it backwards is in the Python engine only.
- Test users and their fictional rows remain in the dev project until the planned pre-real-data reset; the evaluation tables are append-only, so they cannot be deleted row by row.

**Cowork integration, recommended approach** (Anthropic and Supabase docs checked 2026-12-10). A remote MCP server on a Supabase Edge Function exposes only `ingest_batch`, `lookup_job` and `get_config`. It authenticates with a per-connector token (custom connector, static header) or Supabase's OAuth server, and it calls the existing `ingest_apply` with the service key, kept as a function secret. Cowork never gets SQL or admin access. Open design decision: the scoring engine is Python, and Edge Functions run TypeScript. The options are an inbox table processed by the Python importer (simplest, but it still needs this PC for processing), a TypeScript port of the engine, or a hosted Python service.


## Milestone 4 preparation: backups, safe concurrent imports, Cowork plan (2026-12-10)
Everything below was built and tested **locally**. Nothing was deployed, no migration was applied to the live database, and no connector or schedule was created. **The Cowork automation is not operational yet.**

- **Backup and restore** (`docs/BACKUP_AND_RECOVERY.md`):
  - Backups now contain every column of every table, with exact decimals and SHA-256 integrity data, plus the private preferences.
  - Each backup is consistent: it re-reads if data changes mid-backup, and never writes a torn backup.
  - `--verify` checks any backup later.
  - `scripts/restore_supabase.py` generates a one-transaction SQL restore. It refuses to overwrite existing data and re-counts every table before committing.
  - Tested on isolated local PostgreSQL servers (23 checks). A real dev-project backup restored to an identical copy, confirmed by per-table SHA-256.
- **Concurrent imports:** two overlapping imports could create a duplicate job or overwrite newer job details with older ones.
  - This was reproduced locally and fixed by the proposed migration `20261211090000_ingest_serialization.sql`: imports for one owner run one at a time, and stale imports are refused and recomputed.
  - The importer and the dashboard now also read consistently while an import is running.
  - Tested locally (8 checks, plus the SQL suites). It is **not applied** to the live project yet; a rollback script is included.
- **One set of business rules:** `conformance/cases.v1.json` holds cases with expected results (decisions, exact scores, gates, pay, dedup, ranking, ingestion). Any future engine must match it 100%, and a test fails if the Python rules change without the fixture.
- **Plan for the remote connector:** `docs/COWORK_INTEGRATION_PLAN.md` covers option B vs C, the 3-tool MCP connector, authentication, migrations, security controls, costs, deployment, rollback and the computer-off acceptance test.
- Tests: 200 offline tests, `ruff` clean, `pip check` clean.

## Implemented vs planned (updated 2026-12-11)
**Implemented and working today**, on the Supabase development project:
- The Python engine: validation, exact scoring, gates, pay normalisation, deduplication and ranking.
- The Streamlit dashboard, with Supabase sign-in and row-level security.
- Manual imports of batches into Supabase.
- Read-only backups with verification, and a restore generator.
- Fictional sample data only.

**Built and tested locally; on the dev project since 2026-12-11** (migrations 5–7 applied, `ci-connector` deployed and live-tested with a fictional test owner only). **Not yet done:** the Cowork connector, the real owner's profile, the schedule, and the computer-off acceptance test. Each needs the owner's approval; see `docs/DEPLOYMENT_CHECKPOINT.md`.
- **TypeScript engine** (`supabase/functions/_shared/engine/`). It matches the Python engine on 100% of the shared conformance cases, including exact stored text.
- **Restricted MCP connector** `ci-connector`, with three tools: `get_config`, `lookup_job` and `ingest_batch`. It has:
  - token authentication with rotation;
  - per-owner isolation, rate and size limits;
  - idempotent, concurrency-safe saving;
  - an audit log and sanitised errors.
- **Migrations** `20261211090000_ingest_serialization.sql` and `20261211100000_connector.sql`, each with a tested rollback.
- **Scripts:** `scripts/prepare_private_config.py` (writes, never uploads, the approved private configuration) and `scripts/new_connector_token.py`.

**Planned, not built:**
- The Cowork scheduled task and its prompt for the three tools.
- An "Automation" panel in the dashboard.
- Least-privilege database role for the connector, instead of a `service_role` secret key.
- Snapshot-based backups.
- **The computer-off acceptance test.** It is mandatory before the automation can be called operational.

**The Cowork automation is not operational yet.**

Tests (2026-12-11):
- Python: 268 passed.
- TypeScript: 116 passed, including the real-SQL integration (13 steps).
- SQL suites: 16 + 24 + 8 + 16.
- Rollback: verified.

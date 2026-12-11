# Milestone 4 plan: autonomous Cowork integration (computer off)

Status: **PROPOSED, 2026-12-10.** Nothing in this plan has been deployed, applied to the live database or connected. Each step marked **[approval]** needs the owner's explicit approval first.

**Update 2026-12-11:** option B was approved and is now **built and tested locally**, still not deployed. Section 15 lists what changed from this plan. The exact deployment steps, costs, rollback and acceptance test are in `docs/DEPLOYMENT_CHECKPOINT.md`.

**Goal:** a Claude Cowork scheduled task discovers and evaluates jobs and stores them in Supabase, with the owner's computer switched off. The owner reviews results in the dashboard.

## 1. Option B vs option C

Official docs were checked on 2026-12-10:
- Supabase: Edge Function limits, pricing, the MCP-on-Edge-Functions guide, secrets and function auth.
- Anthropic: custom connectors (remote MCP) and Cowork scheduled tasks.
- Render and Fly.io pricing.
- Google Cloud Run pricing could not be read (the page did not load), so its figures are **not verified** here.

| Criterion | **B: MCP server on Supabase Edge Functions (TypeScript)** | **C: hosted Python service (MCP over HTTP)** |
|---|---|---|
| Computer off | Yes. Runs in Supabase's cloud, next to the database. | Yes, once hosted. |
| Development complexity | **Higher once:** port about 1,500 lines of Python rules to TypeScript (validation, scoring, pay, gates, dedup, ingest diff), with exact decimals. Supabase documents an official MCP SDK template. | **Lower:** the Python engine is reused as is; add an MCP wrapper (official Python SDK) and packaging. |
| Long-term maintenance | Two engines (Python for local imports and the dashboard, TypeScript for remote ingestion), kept equal by the conformance gate (section 5). One provider, one bill, one set of secrets. | One engine. A second provider adds a container image, dependency patching and its own outages, logs and secrets. |
| Security | The secret key stays **inside Supabase**: it is injected into the function automatically and never copied anywhere. One fewer place holding the key, and no new account. | The secret key must be copied to a second provider's secret store. More attack surface; two accounts to protect. |
| Reliability | Same platform as the database: no cold-start penalty to speak of, short network path. Risk: free projects pause after 1 week of inactivity, and the docs do not say what that does to functions. | Render free: the service **sleeps after 15 min idle; wake-up takes about 1 min**, so a scheduled call may time out. Cloud Run: scales to zero, with cold starts of seconds (not verified here). |
| Execution limits | Free: 150 s wall clock, **2 s CPU**, 256 MB memory per request; 500,000 invocations/month. A batch of 30 jobs needs milliseconds of CPU, but CPU time must be measured as stored data grows. | Render free: 750 instance-hours/month, ephemeral disk. Fly.io: $1 credit without a card, a card required for more. Cloud Run: not verified. |
| Free tier | Included in the current Supabase Free plan. | Render free: yes, with sleep. Fly.io: card required. Cloud Run: not verified (historically needs a billing account). |
| Recurring cost | $0 on Free. Supabase Pro ($25/month) if pausing or backups become a problem; that applies to both options. | $0 (Render, with sleep) to about $2–5/month always-on (Fly.io), plus the same Supabase cost. |
| Python/TypeScript inconsistency | **Real risk.** Mitigated by shared conformance cases that must pass 100% before any deploy, and by both engines using the same rule data. | None. |
| Cowork compatibility | A remote MCP over HTTPS, reachable on port 443 from Anthropic's cloud. Fits the custom connector's "API key" or OAuth sign-in. Supabase's MCP template is stateless Streamable HTTP. | The same, provided the host is public HTTPS on port 443 and awake. |

**Recommendation: option B, as you preferred.** It is the only option with no second provider. The secret key never leaves Supabase, and nothing sleeps between daily runs.

The drawback is the TypeScript port, with a real risk of the two engines drifting apart. It is contained by three things:
1. the conformance gate (already built: `conformance/cases.v1.json` plus a drift test);
2. rule data shared through the preferences file;
3. a staged rollout under a fictional test account before the real one.

Neither option needs this computer. Choose C instead only if the port's cost or the 2 s CPU limit proves unacceptable in the stage-2 measurement below.

## 2. Final architecture
```
Cowork scheduled task (Anthropic cloud, computer off)
   │  MCP over HTTPS, header "Authorization: Bearer <connector token>"
   ▼
Supabase Edge Function  ci-connector   (verify_jwt = false; checks its own token)
   ├─ get_config   → approved preferences + redacted profile + rubric/schema versions
   ├─ lookup_job   → does this posting exist? latest decision, last seen
   └─ ingest_batch → validate → re-score (TypeScript engine) → dedup → payload
                       │  secret key (injected by Supabase; never leaves the platform)
                       ▼
                   public.ingest_apply  (per-owner lock + stale-state check, one transaction)
Postgres (RLS)  ◄── Streamlit dashboard (publishable key + owner sign-in)
```
- Cowork supplies only the batch content. The owner id, the keys and the rules are fixed on the server.
- A Cowork result that disagrees with the server is quarantined, as today.

## 3. The connector (3 tools only)
| Tool | Input | Output | Notes |
|---|---|---|---|
| `get_config` | none | Approved preferences (weights, threshold, gates, languages, pay target), the approved redacted profile, schema version 1.1, rubric version | Read-only. It never returns rows, contact data or any key. |
| `lookup_job` | `original_url` or `{ats_provider, ats_id, company}` | `{found, title, company, latest_decision, availability, last_seen_at}` | Read-only, for one posting at a time: no listing, no search, no application stages or notes. |
| `ingest_batch` | One batch (schema 1.1), at most 1 MB and 100 jobs *(as built: 2,000,000 bytes and 50 jobs, the schema's limit)* | `{run_id, status, accepted, new_jobs, duplicates, rejected, quarantined, errors[]}` | The server re-validates, re-scores and dedups. It is idempotent by `run_id`, and an exact replay is a no-op. |

**Cowork never receives** the secret or service-role key, SQL access, delete or schema rights, other people's data, application notes or stages, the resume or contact details.

## 4. Authentication
**Recommended: a dedicated, revocable connector token**, using the custom connector's "API key" sign-in sent as `Authorization: Bearer`.
- The token is 256 bits of random data, generated on this computer and shown once: you paste it into the Claude connector settings and nowhere else.
- Only its SHA-256 hash is stored, as the Edge Function secret `CONNECTOR_TOKEN_SHA256`. The function compares hashes in constant time.
- **Revoke:** change or remove the secret. ~~The token stops working immediately, with no redeploy.~~ *Correction (security review, 2026-12-11): secrets are read when an instance starts, so **redeploy** after changing one. For an immediate cut, delete the connector's dedicated Supabase secret key.* **Rotate:** generate a new token and update both places.
- *Verified 2026-12-11 in Anthropic's documentation: custom connectors support a static API key / bearer token, sent over Streamable HTTP.*
- The function runs with `verify_jwt = false`, because it does its own token check. That is the documented pattern for custom auth.
- The owner id is a server secret (`CI_OWNER_USER_ID`). It is never taken from the request.

**Alternative: Supabase's OAuth 2.1 server**, which has a documented MCP template. It needs:
- dynamic client registration;
- a hosted consent screen;
- the project switched to asymmetric JWT signing keys, a project-wide change.

Better suited to several users; more setup and more to get wrong for one owner. Not recommended for the MVP.

**Not used:** the publishable key, user passwords, or exposing the Data API to Cowork.

## 5. Keeping the engines consistent
- **One set of rule data:** weights, threshold, gate names, mandatory languages and pay target all live in the preferences JSON. Both engines read the same file:
  - the Python importer from the private file;
  - the Edge Function from the approved copy in `search_preferences`, served by `get_config`.
- **One schema:** `automations/job_batch.schema.v1_1.json`, validated in TypeScript with a JSON Schema 2020-12 validator.
- **Conformance gate (built):**
  - `conformance/cases.v1.json` holds 25 evaluation cases, dedup keys, ranking and whole-batch ingestion;
  - `tests/test_conformance.py` fails whenever the Python rules change without the fixture being regenerated;
  - the TypeScript test suite must pass **100%** of the same file before every deploy.
- **Exact arithmetic:** decimals with 28 significant digits and half-even rounding (decimal.js configured to match Python). Strict `> 90`. One case already requires `4333.333333333333333333333333`.
- **Production scoring** uses the approved private preferences (stored remotely only after approval, checklist item 21). Tests use the public illustrative file.
- **Later:** once the TypeScript engine has run cleanly for some weeks, the Python importer can call the Edge Function instead of its own engine. That leaves one production engine, with Python kept as the test oracle.

## 6. Code changes
1. `supabase/functions/ci-connector/`:
   - `index.ts`: MCP handler (official SDK, Streamable HTTP, stateless) with the 3 tools;
   - `auth.ts`: token check, request size and job count limits;
   - `engine/*.ts`: port of validation, scoring, compensation, decision, dedup and the ingest diff;
   - `db.ts`: consistent state read using the run-count watermark, then `ingest_apply` with `base_runs`, retried on stale state;
   - `conformance.test.ts`.
2. `supabase/config.toml`: `[functions.ci-connector] verify_jwt = false`.
3. Python (done in this milestone, tested locally):
   - consistent state loading;
   - `base_runs` sent with every import, with stale-state retry;
   - backup, restore and verify tools;
   - the conformance generator and test.
4. Dashboard (small): an "Automation" panel showing the connector audit log and the approved config version.
5. `automations/cowork_prompt.md`: a scheduled-task version that calls only the 3 tools and never reads local files.

## 7. Database migrations
| Migration | Content | State |
|---|---|---|
| `20261211090000_ingest_serialization.sql` | Moves the writer to the private schema `ci_private` (not exposed by the API). A new `ingest_apply` takes a per-owner lock and refuses stale imports (40001). | **Written and tested locally:** 6 SQL checks, plus a race reproduced without it and fixed with it, plus 3 parallel importers. **Not applied.** |
| `2026121110xxxx_connector.sql` (to write) | `search_preferences`: add `profile_text` and an approval stamp; read-only grant to `service_role`. A new append-only table `connector_calls` (tool, time, outcome, run_key, size; RLS; no update or delete). | Planned. *Written 2026-12-11 as `20261211100000_connector.sql`: see section 15.* |

Every migration is applied only with approval, after a backup, first to the dev project, with its SQL test.

## 8. Security controls
- Least privilege:
  - Cowork holds only a revocable token, for 3 narrow tools;
  - the function's database role can select, insert and partially update the job tables only; no delete, truncate or DDL;
  - the core writer is not exposed through the API.
- Input:
  - JSON Schema validation, size and count limits, http(s)-only URLs, finite numbers;
  - external text treated as data and sanitised on display;
  - agent scores and decisions recomputed, with disagreements quarantined.
- Integrity:
  - one transaction per batch, with idempotent `run_id`;
  - per-owner serialization with stale-state refusal;
  - append-only evaluations, history and audit;
  - manual stages never overwritten.
- Privacy:
  - the redacted profile only;
  - no contact data, date of birth, photo, resume, notes or stages leave the database through the connector.
- Monitoring:
  - every call is recorded in `connector_calls`;
  - failed or quarantined runs are visible in the dashboard;
  - weekly local backup with verification.

## 9. Manual actions for the owner
1. Approve this plan and the decisions in section 14.
2. Resolve the open profile items and approve the redacted profile (`profile/PROFILE_VALIDATION_CHECKLIST.md`, items 15–22).
3. Sign in to the Supabase CLI once on this computer (`npx supabase login`, browser). The deploy also needs **[approval]**.
4. In Claude: add a custom connector (URL plus API key), and set its 3 tools to "Allow always". Tools set to "Always ask" can stall scheduled runs.
5. Create the Cowork scheduled task, weekdays 08:00 America/Sao_Paulo **[approval]**. Choose **no local folder**; a folder forces "Require this computer".
6. Turn the computer off for the acceptance test (section 12).

## 10. Expected operating cost
- **Supabase Free: $0.** One run a day is a few calls, far below 500,000 invocations a month.
- **If** the project pauses, or daily Supabase-side backups are wanted: Pro, $25/month.
- **Claude:** scheduled tasks are included in paid plans. Each run uses plan usage (web search and fetch); no API billing.
- **No other service.** Option C would add $0 to about $5 a month.

## 11. Testing strategy
1. **TypeScript unit tests** and the **conformance suite (100%)**.
2. **SQL tests:** `ingest_test.sql` (16), `access_test.sql` (24) and `ingest_serialization_test.sql` (6), run after each migration on the dev project.
3. **Local stack:** the existing local Postgres replica for SQL. If Docker is available, also `supabase start` and `supabase functions serve`.
4. **Staged live tests on the dev project, under the fictional test user.**
   - The function is first deployed with `CI_OWNER_USER_ID` set to the test account; the owner's rows are untouched.
   - MCP Inspector checks: the 3 tools listed, a wrong token refused, an oversized batch refused, replay is a no-op, and the results equal the Python engine on the same batch.
   - The CPU time per batch is measured.
5. **A Cowork manual run** with the computer on, still under the test account.
6. **The computer-off acceptance test** (section 12), under the test account and then for real.
7. **Switch to the real owner:**
   - change one secret;
   - take a backup;
   - run one supervised manual run;
   - then enable the schedule.

## 12. Computer-off acceptance test (mandatory)
**Preconditions:**
- The function is deployed, the connector is created, the tools are set to "Allow always", and the scheduled task exists with no local folder.
- A verified backup was taken.

**Steps:**
1. Note the latest run in the dashboard.
2. Shut the computer down completely (not sleep).
3. Let one scheduled run happen at its time, or set a one-off time 15 minutes ahead.
4. Next day, turn the computer on.

**Pass only if all of these hold:**
- the run log shows the run ran at the scheduled time;
- it called `get_config`, reading the approved remote profile;
- it reached the connector, with a `connector_calls` row timed while the computer was off;
- it saved at least one record that is visible in the dashboard and in `automation_runs`;
- nothing was quarantined unexpectedly;
- the owner's earlier rows are unchanged.

## 13. Deployment and rollback
**Deploy** (each step needs approval):
1. Take a backup and verify it.
2. Apply the migrations on dev, then run their SQL tests.
3. Set the function secrets: the token hash and the owner id (first the test user).
4. `supabase functions deploy ci-connector`.
5. Run the MCP Inspector checks.
6. Create the connector.
7. Run the manual Cowork run.
8. Run the computer-off test.
9. Switch the owner, then enable the schedule.

**Rollback**, fastest first:
1. Pause or delete the scheduled task.
2. Revoke the token (delete or change `CONNECTOR_TOKEN_SHA256`): this cuts access in seconds.
3. `supabase functions delete ci-connector`, or redeploy the previous version from Git.
4. Migration 20261211090000: `supabase/rollback/20261211090000_ingest_serialization.down.sql` restores the previous `ingest_apply` exactly. It was tested locally: apply → roll back (the 16 ingest and 24 access checks pass) → re-apply (6 checks pass).
5. Data: imports only add rows, so a bad run is contained to its own `run_id`. A full rollback means restoring the last verified backup (`docs/BACKUP_AND_RECOVERY.md`), which needs an approved reset first.

## 14. Remaining risks, limitations and owner decisions
- **Engine drift (B):** contained by the conformance gate. Still a residual risk for cases the fixtures do not cover; add a case for each bug found.
- **Older sightings:** a batch with an *older* sighting of a job, imported after a newer one, still updates that job's details and status. This is independent of concurrency. **Decision needed:** should the newest sighting always win (recommended)?
  - **Resolved 2026-12-11.** The owner approved "newest verified sighting wins". It is implemented in both engines, including several sightings of one job inside the same batch.
- **2 s CPU per request:** must be measured in stage 4. If it becomes tight, the fix is to load only the candidate jobs instead of all rows; failing that, fall back to option C.
  - **Done 2026-12-11.** The connector now loads only the candidate jobs (`ci_ingest_context`). Measured locally at about 70 ms of CPU for a 30-job import into 5,000 stored jobs.
- **Free-plan pause:** the docs do not define inactivity or what a pause does to functions. Monitor; Pro removes the risk.
- **Cowork behaviour not fully documented:** timezone handling, missed runs, and whether tasks can read Project files (not needed: `get_config` provides everything).
- **Connector access:** a custom connector is reachable from Anthropic's IP ranges over the public internet. Security rests on the token, the narrow tools and server-side checks.
- **Backups:** made on this computer (manual or weekly). An automated cloud backup would need Pro or a new service: **decision**.
- **The test users and their fictional rows** remain until the approved reset.

## 15. Implementation status (2026-12-11)
Built and tested locally; **not deployed.** Details and test results: `docs/DEPLOYMENT_CHECKPOINT.md`.

**Differences from sections 3–13:**
- **File layout:**
  - `supabase/functions/_shared/engine/`: the TypeScript engine, with exact ports of the Python JSON, URL and Unicode behaviour;
  - `supabase/functions/ci-connector/`: `app.ts` (tools, auth, limits) and `index.ts` (entry point);
  - `supabase/functions/tests/`: conformance, connector and real-SQL integration tests.
- **Limits:** a batch is at most 2,000,000 bytes and 50 jobs; a request at most 8 MB. Rate limits are per hour: `get_config` 60, `lookup_job` 600, `ingest_batch` 30.
- **Database functions used by the connector:** `ci_get_config`, `ci_ingest_context`, `ci_lookup_job`, `ci_call_begin`, `ci_log_call` and `ingest_apply`. There is also `ci_state_snapshot`, a whole-owner consistent snapshot kept for backups.
- **`search_preferences` access:** `service_role` gets **no** read grant. Only `ci_get_config` (security definer) can read the table, and only the latest approved row.
- **State version is mandatory:** `ingest_apply` now refuses a payload without `base_runs`, so stale-state protection cannot be bypassed by leaving the field out.
- **SQL tests:** serialization 8 (was 6); new connector suite 16.

**Review findings fixed 2026-12-11 (each has regression tests):**
- **Security review:**
  - The CPU cost grew with the whole store.
  - The rate limit could be exceeded by parallel calls.
  - The call log could be written directly.
  - A huge array crashed the parser.
  - Database calls ignored the time left.
  - A lost connection was reported as "nothing saved".
  - Token revocation needed a redeploy (now documented).
  - Lookup returned unbounded third-party text.
  - JSON-RPC batch arrays were accepted.
  - The Bearer scheme was case-sensitive.
  - Valid batches with heavy escaping could exceed the request limit.
- **QA differential review:**
  - Timestamps before year 100 were misread.
  - Unicode version differences between Python and the JavaScript engine.
  - Labels such as "en-US, German" hid a required language.
  - The newest sighting inside one batch was ignored.
  - `ci_lookup_job` could describe a different job than the importer would merge into.
  - A first sighting that was already expired got no `expired_at`, and a re-posted job kept it.
  - Number text and reason text differed between the engines.
  - Python crashed on very deeply nested JSON.

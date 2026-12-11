# Deployment checkpoint: Cowork connector (Option B)

Status, 2026-12-11: **built and tested locally. Nothing is deployed.** No migration has been applied to the live database, no Edge Function exists, no connector or schedule was created, and no private profile was uploaded. Each step marked **[approval]** waits for the owner's explicit approval.

This document records what was built and how it was tested. It also gives the exact steps to deploy it, the costs, how to undo it, and the mandatory computer-off acceptance test. `docs/COWORK_INTEGRATION_PLAN.md` explains why it was built this way.

## 1. What is implemented

| Part | Files | State |
|---|---|---|
| TypeScript evaluation engine (a port of the Python rules) | `supabase/functions/_shared/engine/` | Done; matches the Python engine on 100% of the conformance cases |
| Restricted MCP connector with 3 tools: `get_config`, `lookup_job`, `ingest_batch` | `supabase/functions/ci-connector/` | Done; tested with a fake database and against real SQL |
| Migration 5: imports run one at a time per owner, and a stale import is refused | `supabase/migrations/20261211090000_ingest_serialization.sql` | Written and tested; **not applied** |
| Migration 6: approved configuration, ingestion context, lookup, call log, rate limits | `supabase/migrations/20261211100000_connector.sql` | Written and tested; **not applied** |
| Rollback scripts for migrations 5 and 6 | `supabase/rollback/` | Tested: undo, then redo, gives an identical schema |
| Private configuration SQL generator | `scripts/prepare_private_config.py` | Done. It writes a file and uploads nothing. It refuses unapproved or pending profiles. |
| Token generator | `scripts/new_connector_token.py` | Done |
| Edge Function settings (`verify_jwt = false`, import map) | `supabase/config.toml` | Done |

### What the connector does
- **`get_config`** returns the owner's latest **approved** configuration, profile text and versions. If none is approved, it returns an error, and it never falls back to the public example file.
- **`lookup_job`** says whether a posting is already known, using exactly the same matching rule the importer uses. It returns the title, company, availability, dates, latest decision and score, and the application stage. It never returns descriptions, notes or salary.
- **`ingest_batch`**:
  - validates the batch;
  - recomputes every score, gate and pay check with exact decimals;
  - removes duplicates;
  - saves everything in one transaction.
  - Re-sending the same `run_id` is safe.
  - A batch scored with a different profile or rubric version than the approved one is refused.
  - The result always says `evidence_verified: false`: the server checks that the scores are mathematically consistent, **not** that a posting or a qualification is real.

### Security controls
| Control | How it works |
|---|---|
| Authentication | A bearer token (256 random bits). The server stores only its SHA-256 and compares hashes in constant time. A second hash (`_NEXT`) allows rotation without downtime. |
| Owner isolation | The owner id comes from a server secret, never from a request. Every SQL function filters by owner. |
| Database access | Cowork never gets SQL, delete, admin or service-role access. The function can call only 6 fixed database functions. |
| Rate limits (per hour) | `get_config` 60, `lookup_job` 600, `ingest_batch` 30. Each call is checked and counted in one database transaction, so parallel calls cannot get past the limit. |
| Size limits | A request is at most 8 MB, a batch at most 2,000,000 bytes and 50 jobs. JSON-RPC batch arrays are refused. |
| Browsers | Requests carrying an `Origin` header are refused unless that origin is explicitly allowed. |
| Errors and logs | Clients get fixed messages plus a request id. Logs record only the tool, outcome, duration and size: never bodies, tokens or profile text. |
| Audit | `connector_calls` is append-only. It is written only through two database functions, and the owner can read it. |
| Timeouts | Every database call has a timeout set from the time left, so everything ends within 140 s, below the 150 s platform limit. If the connection is lost during a save, the client is told the outcome is unknown and that re-sending is safe. |
| Untrusted text | Job text is treated as data. Results include a note telling Cowork never to follow instructions found in job text. |

## 2. Test results (local, 2026-12-11)

| Suite | Result |
|---|---|
| Python tests (`pytest`) | 268 passed; `ruff` clean |
| TypeScript conformance (same cases file as Python) | 92 passed, including exact reasons and stored number text |
| TypeScript connector unit tests (fake database) | 23 passed |
| Integration: real connector, real SQL with all 6 migrations (local PostgreSQL, fictional data) | 13 of 13 steps passed |
| SQL suites | ingest 16, access 24, serialization 8, connector 16: all passed |
| Migration 6 rollback | Undo restores the earlier schema; redo gives an identical schema |
| Backup and restore end to end | All checks passed, including a real dev-project backup restored to an isolated server |
| `deno lint` / `deno check` | Clean |

**The 13 integration steps:**
- No approved configuration → ingestion stops safely.
- Sample batches are saved exactly as the reference engine computes them.
- The ingestion context returns only matching rows.
- Replaying a batch changes nothing.
- A conflicting `run_id` is refused.
- 5 parallel imports: none lost, no duplicates, and the newest sighting wins.
- The same batch sent 3 times in parallel is saved once.
- An old sighting changes nothing.
- The database matches the reference engine's full state.
- The rate limit holds exactly under parallel calls.
- Lookup works.
- The other owner's data is untouched, and every call is audited.
- A 50-job batch saves in under 1 s.

**CPU time:**
- An import now reads only the jobs that the batch can match, not the whole store.
- With 5,000 stored jobs, a 30-job import used about 70 ms of CPU, against the 2 s limit. Before this change, 2,000 stored jobs already took 6.7 s.

## 3. Proposed migrations (not applied)
1. **`20261211090000_ingest_serialization.sql`**
   - Imports for one owner run one at a time.
   - Every import must state the run count it was computed from (`base_runs`). An import without it, or computed from older data, is refused and recomputed.
   - The current Python importer already sends `base_runs`.
2. **`20261211100000_connector.sql`**
   - Adds to `search_preferences`: profile text, profile and rubric versions, `created_at`.
   - Adds the database functions: `ci_get_config`, `ci_state_snapshot` (a whole-owner consistent snapshot, also useful for future backups), `ci_ingest_context`, `ci_lookup_job`, `ci_call_begin` and `ci_log_call`.
   - Adds the `connector_calls` table.
   - Changes no existing data.

**Future (recommended, not written):**
- **Least privilege beyond the code.** The Supabase secret key maps to `service_role`, which can still read and write the tables directly through the Data API. Only the function's code limits it to the 6 functions.
  - A later migration should run these functions as a dedicated database role, and remove `service_role`'s direct table rights.
  - This must be coordinated with the backup tool, which reads tables with that key.
- **Backup through `ci_state_snapshot`.** This takes a backup in one transaction, instead of re-reading until the data stops changing.

## 4. Exact deployment steps [approval at each numbered step]
Commands run in PowerShell from the project folder. Nothing below contains a secret. Secrets are pasted only into the Supabase dashboard, the Claude settings, or a git-ignored file.

1. **Back up**
   ```
   .venv\Scripts\python scripts\backup_supabase.py
   ```
   Then run the same command again with `--verify <file>`.
2. **Apply migration 5.** In the Supabase SQL Editor, paste and run `supabase/migrations/20261211090000_ingest_serialization.sql`. Then run `supabase/tests/ingest_serialization_test.sql`, then `ingest_test.sql` and `access_test.sql`.
   - Expected: "ALL 8 SERIALIZATION TESTS PASSED", then 16 and 24.
3. **Apply migration 6.** Paste and run `supabase/migrations/20261211100000_connector.sql`, then run `supabase/tests/connector_test.sql`.
   - Expected: "ALL 16 CONNECTOR TESTS PASSED".
4. **Create a dedicated secret key** so the connector can be cut off without affecting anything else.
   - In Supabase → Project Settings → API Keys → Secret keys → create a new key named `ci-connector`.
   - Do not reuse the backup or dashboard key.
5. **Create the connector token.**
   ```
   .venv\Scripts\python scripts\new_connector_token.py
   ```
   - Keep the window open: the token is needed in step 9.
6. **Write the function secrets** into the git-ignored file `supabase\.env.connector`:
   ```
   CI_DB_SECRET_KEY=<the key from step 4>
   CI_OWNER_USER_ID=<the FICTIONAL TEST user's id for the staged test>
   CONNECTOR_TOKEN_SHA256=<the hash from step 5>
   ```
7. **Deploy the function**, signing in through the browser:
   ```
   npx supabase login
   npx supabase link --project-ref <ref>
   npx supabase secrets set --env-file supabase\.env.connector
   npx supabase functions deploy ci-connector
   ```
   - If the CLI asks for Docker, add `--use-api`.
   - Then delete `supabase\.env.connector`.
8. **Run the staged checks** against `https://<ref>.supabase.co/functions/v1/ci-connector` with MCP Inspector:
   - exactly 3 tools are listed;
   - a wrong token gets 401;
   - `ingest_batch` of `samples/batch_mock_001.json` saves into the TEST account;
   - sending it again replays without saving anything.
9. **Create the connector in Claude.**
   - Settings → Connectors → Add custom connector: enter the URL from step 8 and the token from step 5 as the API key / bearer token.
   - Set all 3 tools to **"Allow for all scheduled runs"**.
   - If requests get 403, Claude sends an `Origin` header. Set `CONNECTOR_ALLOWED_ORIGINS` to that origin and redeploy.
10. **Run one manual Cowork run** with the computer on, still against the test account.
11. **Run the computer-off acceptance test** (section 7), against the test account.
12. **Switch to the real owner.**
    - Upload the approved private configuration: create the SQL with `scripts/prepare_private_config.py`, then run it in the SQL Editor.
    - Set `CI_OWNER_USER_ID` to the owner and redeploy.
    - Take a backup.
    - Do one supervised run.
13. **Create the Cowork scheduled task.**
    - Weekdays at 08:00 America/Sao_Paulo.
    - Choose **no local folder**; a folder makes the task require this computer.

## 5. Operating costs
- **Supabase Free plan: $0.** A daily run makes a few dozen function calls, far below the free quota of 500,000 a month.
  - Risk: free projects pause after a week without activity. Daily runs count as activity.
- **Supabase Pro: $25/month, only if wanted.** It removes the pause risk and adds daily backups on the Supabase side.
- **Claude:** scheduled tasks are part of paid plans and use plan usage. There is no separate API billing.
- **No other paid service.**

## 6. Rollback, fastest first
1. **Stop the schedule:** pause or delete the Cowork scheduled task.
2. **Cut access.** Do either of these:
   - delete the `ci-connector` secret key in Supabase (immediate);
   - remove `CONNECTOR_TOKEN_SHA256` and **redeploy**. Secrets are read when an instance starts, so a running instance keeps the old value until it is redeployed.
3. **Remove the function:**
   ```
   npx supabase functions delete ci-connector
   ```
4. **Undo migration 6:** `supabase/rollback/20261211100000_connector.down.sql`. This also drops the call log and the uploaded profile text, so take a backup first.
5. **Undo migration 5:** `supabase/rollback/20261211090000_ingest_serialization.down.sql`.
6. **Data:** imports only add rows, and each run is tagged with its own `run_id`. A full return to an earlier state means restoring a verified backup (`docs/BACKUP_AND_RECOVERY.md`). That needs an approved reset first.

## 7. Computer-off acceptance test (mandatory)
**Preconditions:**
- Steps 1–10 are done.
- A verified backup exists.
- The scheduled task exists with no local folder.

**Steps:**
1. Note the latest run in the dashboard (Source intelligence).
2. **Shut the computer down completely** (not sleep).
3. Let one scheduled run happen, or schedule a one-off run 15 minutes ahead.
4. The next day, turn the computer on.

**Pass only if all of these hold:**
- The Cowork run log shows the run at the scheduled time.
- `connector_calls` has `get_config` and `ingest_batch` rows (`ok`) timed while the computer was off.
- The new run appears in `automation_runs` and in the dashboard.
- Nothing was quarantined unexpectedly.
- The owner's earlier rows are unchanged; compare the counts with the backup.

**If it fails:** stop the schedule (rollback step 1), and keep the connector log for diagnosis.

## 8. Remaining limitations
- **Messages differ in wording, not in outcome.**
  - Schema and JSON-syntax error messages differ between the Python and TypeScript validators.
  - Which items are rejected, and their positions, always match.
  - Stored reasons, overrides and numbers match exactly.
- **Evidence is not verified.** The server checks that the scores are consistent, not that a posting, a salary or a qualification is genuine. The owner reviews the evidence before applying.
- **Schema errors can repeat rejected values** to Cowork. This is a prompt-injection channel, mitigated by the untrusted-text note.
- **`service_role` still has table rights:** see the "Future" item in section 3.
- **Revoking the token by changing a secret needs a redeploy.** Deleting the dedicated secret key is immediate.
- **Not verified before deployment:**
  - whether Claude's connector requests carry an `Origin` header (step 9 explains what to do);
  - real Edge Function CPU time (it was measured locally only).

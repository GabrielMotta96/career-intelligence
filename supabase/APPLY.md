# Applying the database to the Supabase development project

Do this only in the **development** project (`career-intel-dev`), with **no real job data**.
Never paste keys, passwords or connection strings into chat. Error messages are fine to share: they contain no secrets.

## 0. Project settings (once)
1. **Two-factor sign-in:** turn it on in Supabase (Account → Security) and in GitHub if you signed in with GitHub.
2. **Turn off public sign-ups:** Authentication → Sign In / Providers → turn **off** "Allow new users to sign up".
3. **Create your dashboard user:** Authentication → Users → **Add user** → **Create new user**. Enter your email and a strong password, tick **Auto Confirm User**, and keep the password in a password manager.

## 1. Create the tables
1. Open **SQL Editor** → **New query**.
2. Open `supabase/migrations/20261210120000_init.sql` in VS Code, select all (Ctrl+A), copy, and paste it into the editor.
3. Click **Run**.
4. Expected: **"Success. No rows returned."**
   - If anything fails, nothing is applied, because the file runs as a single transaction.
   - Send me the error text.
   - Don't run the file twice: a second run fails with "already exists", which is harmless but noisy.

## 2. Run the access test
1. **New query** → paste all of `supabase/tests/access_test.sql` → **Run**.
2. Expected: a red error that says:
   `ALL 24 ACCESS TESTS PASSED - this error is expected; it rolls back all test data.`
   - That error is intentional: it undoes everything the test created, so the two test users and the fake rows vanish.
   - A message starting with **FAIL** names the broken rule. Stop and send it to me.
3. Optional check: Authentication → Users should still show only **your** user.

## 3. Quick visual check
- **Table Editor:** 11 tables (`jobs`, `evaluations`, `applications`, …). None of them should show an "RLS disabled" or "Unrestricted" warning.
- **Advisors → Security Advisor:** click to run it, then send me the list of warnings, if any.

## Already tested locally
Before handing this over, both files were run against a local throwaway PostgreSQL that mimics Supabase's roles and `auth.uid()`:
- The migration applied cleanly and every table has RLS.
- All 24 access checks passed and no rows were left behind.
- Five deliberately broken setups were each caught by the test: a leaky read policy, the dashboard inserting jobs, the dashboard editing titles, mutable evaluations, and anonymous reads.

---

# Step 3 — connecting the app (added 2026-12-10)

Sections 4–5 change only database **functions**, not data. Section 6 reads data and writes nothing. Section 7 is the **first write** of data into Supabase, so do it only after you approve it.

## 4. Add the import functions
1. SQL Editor → **New query** → paste all of `supabase/migrations/20261210180000_ingest_functions.sql` → **Run**.
2. Expected: **"Success. No rows returned."**
   - If Supabase shows a "Potential issue detected" dialog, choose to run the query anyway: this file adds functions only and changes no table.
   - The file runs as one transaction: if anything fails, nothing is applied. Send me the error text.
3. **New query** → paste all of `supabase/migrations/20261210190000_service_role_grants.sql` → **Run** → expect **"Success. No rows returned."**
   - This gives the secret key's role (`service_role`) access to the tables. In this project it does not get that access automatically: the first test run failed with "permission denied for table automation_runs".
   - The access is limited to reading, adding rows, and updating jobs, sources and applications. It cannot delete anything.
4. **New query** → paste all of `supabase/migrations/20261210200000_service_role_least_privilege.sql` → **Run** → expect **"Success. No rows returned."**
   - This removes three permissions (TRUNCATE, REFERENCES, TRIGGER) that this project gives `service_role` on every new table. TRUNCATE could empty a table and bypass the append-only history. The import needs none of them.

## 5. Run the import test
1. **New query** → paste all of `supabase/tests/ingest_test.sql` → **Run**.
2. Expected red error:
   `ALL 16 INGEST TESTS PASSED - this error is expected; it rolls back all test data.`
   - As before, the error is intentional: it erases the test users and fake rows.
   - A message starting with **FAIL** names the broken rule. Stop and send it to me.
   - `FAIL I0: service_role is missing privileges` means step 4.3 was not applied.
   - `FAIL I0: service_role has more privileges than the import needs (…)` means step 4.4 was not applied.

## 6. Read-only connection check (writes nothing)
In VS Code: **Terminal → New Terminal**, then run:
```
.\.venv\Scripts\python scripts\import_batch.py --samples --dry-run
```
- **Expected:** a first line `Supabase project: <your project id> · mode: DRY RUN (nothing will be written)`, then one line per sample file ending in `would write …`.
  - `batch_invalid.json` showing `"status": "failed"` is correct: that file is broken on purpose.
  - Each file is checked separately against the current, empty database, so the dry-run counts don't add up the way a real import does.
- **`Cannot start: Supabase settings: …`:** `.env` has a problem. The message names the setting, never its value.
- **`HTTP 401`:** the secret key in `.env` is wrong or was revoked.
- **`network error`:** check your internet connection, or whether the project is paused (free projects pause after a week without use; resume them on the project's Home page).

## 7. Load the fictional sample data (first real write — only after approval)
```
.\.venv\Scripts\python scripts\import_batch.py --samples
```
- **Expected:** each line ends in `— saved`. `batch_invalid.json` still ends in `nothing to write`/`failed`: it is rejected by design, and that rejection is recorded in the audit table.
- **Each batch is saved in one transaction.** If a line says `NOT SAVED`, nothing from that file was written. Send me the message.
- **Running it again is safe.** Already-imported batches are recognised by their `run_id`, and nothing changes.

## 8. Open the dashboard with Supabase
1. `.env` already contains `CI_BACKEND=supabase`.
2. Double-click `run_dashboard.bat`, or restart it if it is already open.
3. The browser shows **Sign in**. Use the email and password of the user you created in step 0.3.
4. The sidebar says **SUPABASE DEVELOPMENT PROJECT**. Changing a stage or a favorite saves it to Supabase immediately.
5. **Sign out:** the button in the sidebar. Closing the browser tab also ends the session.
6. **Back to local mock data:** set `CI_BACKEND=local` in `.env` and restart the dashboard.

## 9. Start over (development only, destructive — ask first)
`supabase/dev/reset_dev_data.sql` deletes **all** job data in the project:
- Deleted: every job, evaluation, application, history row and audit row.
- Kept: the tables, the functions, the security rules and your user.

Use it only to clear the mock data before the first real batch.

## Step 3 — already tested locally
Both new SQL files and the Python code were run together against a throwaway local PostgreSQL that mimics Supabase. 32 checks passed:
- **Same results as the local mock store:** the fictional samples produce the same scores, decisions, pay status, stages, sources and history.
- **Re-imports are safe:**
  - Repeating a batch changes nothing.
  - A stage you set by hand survives re-discovery.
  - Favorites and last-seen dates are never rolled back.
- **A batch is all-or-nothing:** a batch with one corrupted row was refused completely and left no rows behind.
- **Access is limited:**
  - Another user sees nothing of yours and can't change your stages.
  - The dashboard and anonymous visitors can't call the import function.
  - The dashboard can't edit job content.
- **Both SQL tests pass:** `ingest_test.sql` (16 checks) and `access_test.sql` (24 checks), with nothing left behind.
- **The tests catch real faults:** three deliberately broken versions of the functions were each caught. One overwrote manual stages, one let the dashboard call the import, and one moved dates backwards.
- **Correction (same day):** the local copy of Supabase had wrongly given `service_role` automatic access to new tables, which the real project does not. It now gives none, the real project's `permission denied` error was reproduced locally, and migration `20261210190000_service_role_grants.sql` fixes it. All checks pass again, and without the fix the test stops at `FAIL I0`.

# Milestone 4 — proposed, NOT applied (added 2026-12-10)

## 10. Serialise imports (only after the owner approves)
Migration `20261211090000_ingest_serialization.sql` makes overlapping imports safe: one at a time per owner, and an import computed from data that changed in the meantime is refused and recomputed. Apply it before any unattended (scheduled) import.
1. Take a backup and verify it: `scripts/backup_supabase.py`, then `--verify` (see `docs/BACKUP_AND_RECOVERY.md`).
2. SQL Editor → paste the whole migration → **Run**. Expected: "Success. No rows returned".
3. Run `supabase/tests/ingest_serialization_test.sql`. Expected: `ERROR: ALL 8 SERIALIZATION TESTS PASSED - this error is expected...` *(8 since 2026-12-11: an import without `base_runs` is now refused)*
4. Run `supabase/tests/ingest_test.sql` and `access_test.sql` again. Expected: 16 and 24 passed.

The importer already works both before and after this migration. **To undo it**, run `supabase/rollback/20261211090000_ingest_serialization.down.sql`.

## 11. Connector functions (only after the owner approves; after section 10)
Migration `20261211100000_connector.sql` adds what the Cowork connector needs:
- the approved configuration with profile text and versions;
- the ingestion context, lookup, rate limit and call log functions;
- the append-only `connector_calls` table.

It changes no existing data.
1. Take a backup and verify it.
2. SQL Editor → paste the whole migration → **Run**. Expected: "Success. No rows returned".
3. Run `supabase/tests/connector_test.sql`. Expected: `ERROR: ALL 16 CONNECTOR TESTS PASSED - this error is expected...`
4. Run `ingest_test.sql`, `access_test.sql` and `ingest_serialization_test.sql` again. Expected: 16, 24 and 8.

**To undo it**, first stop and remove the `ci-connector` function. Then run `supabase/rollback/20261211100000_connector.down.sql`, which drops the call log and the profile columns, so take a backup first. Full deployment order: `docs/DEPLOYMENT_CHECKPOINT.md`.

## 12. Write-privilege hardening (migration 7; only after the owner approves; after section 11)
Migration `20261211110000_service_role_write_hardening.sql` removes every direct write right of `service_role` (any secret key, including the connector's) on the 10 Career Intelligence tables. It keeps SELECT, which backups and the loader need. Imports still work: `ingest_apply` and its internal core now run as their owner (`SECURITY DEFINER`, empty `search_path`). The internal core can no longer be called directly by any API role. No data changes; no app change needed.
1. Take a backup and verify it.
2. SQL Editor → paste the whole migration → **Run**. Expected: "Success. No rows returned". If it stops with "apply as the table owner", nothing changed: run it from the SQL Editor (role `postgres`).
3. Run `supabase/tests/privilege_test.sql`. Expected: `ERROR: ALL 10 PRIVILEGE TESTS PASSED - this error is expected...`
4. Run `ingest_test.sql`, `access_test.sql`, `ingest_serialization_test.sql` and `connector_test.sql` again. Expected: 16, 24, 8 and 16. (`ingest_test.sql` accepts both privilege models since 2026-12-11.)

**To undo it**, run `supabase/rollback/20261211110000_service_role_write_hardening.down.sql`. It restores the earlier grants and function modes exactly (tested locally: down then up gives the same state).

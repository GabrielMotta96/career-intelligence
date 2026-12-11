# Backup and recovery

**Why this exists:** the Supabase Free plan has no database backups of its own. Backups are taken on the owner's computer and stay there, in the git-ignored `backups/` folder.

## What a backup contains
`scripts/backup_supabase.py` writes `backups/supabase-<project>-<UTC time>.json` and a matching `.sha256` file. The backup holds:

- **Every column** of every row the owner has in these 10 tables:
  - `automation_runs`
  - `jobs`
  - `sources`
  - `evaluations`
  - `source_checks`
  - `job_sources`
  - `applications`
  - `application_stage_history`
  - `quarantine`
  - `ingestion_audit`

  Ids and the evaluation order (`seq`) are kept. Numeric values (scores, pay) are read as text, so no digit is lost.
- **A manifest:** the row count and SHA-256 of each table.
- **The private preferences file** (`CI_PREFERENCES_PATH`), including the real salary target. It is needed to explain past scores.

**Not covered:**
- The `search_preferences` table. The import key cannot read it, by design, and the app does not use it.
- Supabase Auth users. A restore needs the user to exist; see "Restore" below.
- Everything in `profile/` except the preferences file: resume, professional context and checklist. Keep your own copy, for example in an encrypted personal drive.

**Privacy:** a backup contains private job, application and salary data.
- Never commit, upload or share it.
- `backups/` is git-ignored, and a test checks this.

## Consistency
The Data API reads one table per request. The backup therefore records a **watermark** before and after reading: the row count of every table plus the change stamps of jobs, applications and sources.

- If an import or a dashboard change happened while it was reading, it reads everything again, up to 3 times.
- If the data never stops changing, it writes **no** file. A backup is never built from a torn read.
- The importer and the dashboard load data the same way, using the run count as their watermark.

## Integrity checks
A backup is verified twice: when it is taken, and with `--verify` at any time later. The checks:

- The file's SHA-256 matches its `.sha256` file. This catches any byte that changed.
- Each table's SHA-256 and row count match the manifest. This catches an edited row.
- Every row belongs to the same owner.
- Primary keys are present and unique.
- Every reference resolves inside the backup: an evaluation's job and run, each source link, each application's job, and so on.

## Procedures
Run from the project folder in PowerShell.

**Take a backup**, for example before every risky change and weekly once real data exists:
```powershell
.venv\Scripts\python scripts\backup_supabase.py
```
It is read-only, and its last line says whether the private preferences were included.

**Verify a backup:**
```powershell
.venv\Scripts\python scripts\backup_supabase.py --verify backups\supabase-....json
```

**Restore:**
1. Create the restore script. It verifies the backup first and writes nothing to Supabase:
   ```powershell
   .venv\Scripts\python scripts\restore_supabase.py backups\supabase-....json
   ```
   If the user id is different (a new project, or the account was re-created), add `--owner <user id>`.
2. Make sure the target project has all migrations applied (`supabase/APPLY.md`) and that the user exists: sign up once in the dashboard.
3. Open the generated `backups\restore-....sql`. Paste it whole into the target project's **SQL Editor** and run it once. The script:
   - refuses to run if the project already has Career Intelligence data for that user. **It never overwrites or deletes anything.** To restore over existing data, an approved reset (`supabase/dev/reset_dev_data.sql`) must come first;
   - inserts everything in **one transaction**, re-counts every table, and rolls everything back if anything differs.
4. Check the result: sign in to the dashboard and compare the counts on the Overview page, or take a new backup and compare its manifest with the old one. They must be identical.
5. Delete the `.sql` file afterwards. It contains your data.

## How this was tested (2026-12-10)
These tests used throwaway local PostgreSQL servers configured like Supabase (same roles, grants and migrations), with fictional data. The checks:

- backup of one owner while another user also has data;
- an exact 26-digit score preserved;
- a tampered row, a changed byte and a missing referenced row are all detected;
- an import landing mid-backup is re-read;
- never-stable data produces no file;
- the restore gives every row back identically (ids, order, timestamps, numerics);
- a second restore is refused, and so is a missing user;
- restoring under a different user id (`--owner`) works;
- the app works after the restore, and the next import continues the evaluation order.

The real dev-project backup was also restored into an isolated local server: a backup of the restored copy has identical per-table SHA-256 values. Unit tests for these checks are in `tests/test_backup.py`.

## Changes after the reliability review (2026-12-11)
- **Format `career-intelligence-backup-3`:**
  - adds a SHA-256 of the private preferences, verified like the tables;
  - format 2 files can still be read and restored.
- **Paging:** a Data API read that returns fewer rows than the reported total now fails, instead of producing a short backup. Without a reported total, reading continues until an empty page.
- **Restore:**
  - takes the same per-owner import lock, so no import can run in the middle of a restore;
  - generated ids (`evaluations.seq`, `ingestion_audit.id`) are re-issued by the target database, in the original order. This avoids sequence collisions with existing rows, and the order is preserved.
  - Column names are validated before they are written into SQL.
- **Integrity is not authenticity:** a checksum detects corruption, not deliberate tampering by someone who can also rewrite the `.sha256` file.
  - Backup files are **not encrypted.** Keep them on an encrypted disk (BitLocker), outside synced folders such as OneDrive, and never in Git.
- **Watermark:** sound for single-owner use, but not a hard guarantee.
  - Migration 6 adds `ci_state_snapshot`, which reads everything in one SQL statement (one consistent snapshot).
  - A future backup version can use it once the migration is approved.
- **Tested 2026-12-11:** the end-to-end harness passed again, including a restore next to another owner's rows, and the real dev backup restored into an isolated server.

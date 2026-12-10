"""Turn a verified backup into a one-transaction SQL restore script (writes nothing to Supabase).

Usage (from the project folder):
  .venv\\Scripts\\python scripts\\restore_supabase.py backups\\supabase-....json
  .venv\\Scripts\\python scripts\\restore_supabase.py FILE --owner <user uuid>   (new project/user)

The script verifies the backup (checksums, counts, references) and writes
backups/restore-<backup name>.sql. You then run that file yourself, once, in the SQL Editor of
the target project. The SQL:
  * refuses to run if that project already has Career Intelligence data for the user, so it can
    never overwrite or delete anything; restore into an empty project (or after an approved reset);
  * inserts everything in one transaction, keeping every id and the evaluation order;
  * re-counts every table before committing; any difference rolls everything back.
The .sql file contains your private data: it stays in the git-ignored backups/ folder. Delete
it after use.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from backup_supabase import verify_file  # noqa: E402

from career_intel.backup import BackupError, restore_sql  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("backup", type=Path)
    ap.add_argument("--owner", help="restore for this user id instead of the original owner")
    ap.add_argument("--out", type=Path, help="output .sql path (default: backups/restore-<name>.sql)")
    args = ap.parse_args(argv)
    problems = [p for p in verify_file(args.backup) if "skipped" not in p]
    if problems:
        print("Backup is NOT valid; no restore script written:")
        print("\n".join(f"  - {p}" for p in problems))
        return 1
    try:
        sql = restore_sql(json.loads(args.backup.read_text(encoding="utf-8")), args.backup.name,
                          args.owner)
    except (BackupError, ValueError) as exc:
        print(f"Cannot generate the restore script: {exc}")
        return 1
    out = args.out or ROOT / "backups" / f"restore-{args.backup.stem}.sql"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(sql, encoding="utf-8")
    print(f"Restore script written: {out}")
    print("Run it once in the SQL Editor of the TARGET project. It refuses to run if that project "
          "already has data for the user, so it can never overwrite anything.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

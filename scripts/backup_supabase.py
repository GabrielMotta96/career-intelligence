"""Back up your Supabase data to a dated, verifiable JSON file on this computer (read-only).

Usage (from the project folder):
  .venv\\Scripts\\python scripts\\backup_supabase.py              take a backup
  .venv\\Scripts\\python scripts\\backup_supabase.py --verify FILE  check an existing backup

Reads every column of every Career Intelligence row you own with the secret key. If an import
or a dashboard change happens while it reads, it reads again, so the file is one consistent
state (see career_intel/backup.py). Writes backups/supabase-<project>-<UTC time>.json plus a
.sha256 file. Nothing in Supabase is changed.

The backups/ folder is git-ignored: backups contain your job and application data and your
private preferences (salary target). Never commit or share them. Restore: scripts/restore_supabase.py.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel.backup import BackupError, file_digest, take_backup, verify  # noqa: E402
from career_intel.supabase_client import (  # noqa: E402
    SupabaseError,
    load_dotenv,
    service_client,
    settings_from_env,
)


def write_backup(doc: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = doc["created_at"][:19].replace("-", "").replace(":", "").replace("T", "-")
    path = out_dir / f"supabase-{doc['project']}-{stamp}.json"
    data = json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    path.with_name(path.name + ".sha256").write_text(f"{file_digest(data)}  {path.name}\n",
                                                     encoding="ascii")
    return path


def verify_file(path: Path) -> list[str]:
    """Problems with a backup file (empty = good). Checks the .sha256 file when present."""
    try:
        data = path.read_bytes()
        doc = json.loads(data)
    except (OSError, ValueError) as exc:
        return [f"cannot read {path.name}: {type(exc).__name__}"]
    problems = []
    side = path.with_name(path.name + ".sha256")
    if side.exists():
        if side.read_text(encoding="ascii").split()[0] != file_digest(data):
            problems.append("file does not match its .sha256 (modified or corrupted)")
    else:
        problems.append("no .sha256 file next to the backup (file-level check skipped)")
    return problems + verify(doc)


def _private_preferences() -> dict | None:
    raw = os.environ.get("CI_PREFERENCES_PATH")
    if not raw:
        return None
    p = Path(raw) if Path(raw).is_absolute() else ROOT / raw
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--verify", metavar="FILE", type=Path, help="check an existing backup file")
    args = ap.parse_args(argv)
    if args.verify:
        problems = verify_file(args.verify)
        hard = [p for p in problems if "skipped" not in p]
        for p in problems:
            print(("WARNING: " if p not in hard else "PROBLEM: ") + p)
        print("Backup is NOT valid." if hard else f"Backup OK: {args.verify.name}")
        return 1 if hard else 0

    load_dotenv(ROOT / ".env")
    try:
        settings = settings_from_env(need_secret=True)
    except SupabaseError as exc:
        print(f"Cannot start: {exc}")
        return 2
    project = settings.url.split("//", 1)[1].split(".", 1)[0]
    prefs = _private_preferences()
    client = service_client(settings)
    try:
        doc = take_backup(client.select, settings.owner_id, project, prefs)
    except (SupabaseError, BackupError) as exc:
        print(f"Backup failed, no file written: {exc}")
        return 1
    finally:
        client.close()
    path = write_backup(doc, ROOT / "backups")
    problems = [p for p in verify_file(path) if "skipped" not in p]
    if problems:
        print(f"Backup written but FAILED re-verification: {'; '.join(problems)}")
        return 1
    print(f"Backup written and verified: {path.relative_to(ROOT)} (+ .sha256)")
    print("Rows: " + ", ".join(f"{t}={m['rows']}" for t, m in doc["manifest"].items()))
    print("Private preferences included: " + ("yes" if prefs else "NO (CI_PREFERENCES_PATH not set)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

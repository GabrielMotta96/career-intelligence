"""Back up your Supabase data to a dated JSON file on this computer (read-only).

Usage (from the project folder):
  .venv\\Scripts\\python scripts\\backup_supabase.py

Reads every Career Intelligence row you own with the secret key and writes
backups/supabase-<project>-<UTC time>.json. Nothing in Supabase is changed. The backups/
folder is git-ignored: backups contain your job and application data and must never be
committed or shared. Restoring is not automated yet (see README, known limitations).
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel.supabase_client import (  # noqa: E402
    SupabaseError,
    load_dotenv,
    service_client,
    settings_from_env,
)
from career_intel.supabase_store import _COLUMNS  # noqa: E402


def backup(client, owner_id: str, project: str, out_dir: Path) -> tuple[Path, dict[str, int]]:
    tables = {name: client.select(name, cols, {"owner_id": f"eq.{owner_id}"}, order)
              for name, (cols, order) in _COLUMNS.items()}
    now = datetime.now(UTC)
    doc = {"format": "career-intelligence-backup-1", "created_at": now.isoformat(),
           "project": project, "owner_id": owner_id, "tables": tables}
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"supabase-{project}-{now:%Y%m%d-%H%M%S}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return path, {name: len(rows) for name, rows in tables.items()}


def main() -> int:
    load_dotenv(ROOT / ".env")
    try:
        settings = settings_from_env(need_secret=True)
    except SupabaseError as exc:
        print(f"Cannot start: {exc}")
        return 2
    project = settings.url.split("//", 1)[1].split(".", 1)[0]
    client = service_client(settings)
    try:
        path, counts = backup(client, settings.owner_id, project, ROOT / "backups")
    except SupabaseError as exc:
        print(f"Backup failed, no file written: {exc}")
        return 1
    finally:
        client.close()
    print(f"Backup written: {path.relative_to(ROOT)}")
    print("Rows: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

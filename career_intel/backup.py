"""Consistent, verifiable backups of the owner's Supabase rows, and restore-SQL generation.

Backup:  every column of every Career Intelligence table the secret key may read, for one owner.
         The Data API cannot read several tables in one database snapshot, so the backup takes a
         "watermark" (row counts plus change stamps) before and after reading. If anything changed
         while it was reading, it reads again (up to 3 times), else it fails: a backup is never
         written from a torn read. Numeric values are read as text, so no digit is lost.
Verify:  format, owner, per-table SHA-256 and counts, unique keys, and that every reference
         points to a row inside the backup.
Restore: a single-transaction SQL script for the Supabase SQL Editor. It takes the owner's
         ingestion lock, refuses to run if the target already holds data for that owner (it never
         overwrites or deletes), checks the row counts before committing, and keeps all ids and
         the evaluation order. Generated numbers (evaluations.seq, ingestion_audit.id) are shared
         by every owner of the project, so they are issued afresh, in the original order, instead
         of being copied: copying them could collide with another owner's rows or move a sequence.
Integrity: SHA-256 per table and of the private preferences detects corruption and accidental
         edits. It does not prove authenticity (whoever can edit the file can edit the sidecar):
         keep backups on an encrypted disk that only you can read.
"""

# ruff: noqa: S608 - restore_sql builds SQL text on purpose. Only fixed table/column names, UUIDs
# validated by uuid.UUID, and integers are interpolated; row data is inside a random dollar-quote
# tag that is checked not to occur in the data.
from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime

FORMAT = "career-intelligence-backup-3"
READABLE_FORMATS = ("career-intelligence-backup-2", FORMAT)  # 2: no preferences digest

# Insert order respects foreign keys. Value: (stable order for paging, primary-key columns).
TABLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "automation_runs": ("id.asc", ("id",)),
    "jobs": ("id.asc", ("id",)),
    "sources": ("id.asc", ("id",)),
    "evaluations": ("id.asc", ("id",)),
    "source_checks": ("id.asc", ("id",)),
    "job_sources": ("job_id.asc,source_id.asc,listing_url.asc", ("job_id", "source_id", "listing_url")),
    "applications": ("job_id.asc", ("job_id",)),
    "application_stage_history": ("id.asc", ("id",)),
    "quarantine": ("id.asc", ("id",)),
    "ingestion_audit": ("id.asc", ("id",)),
}
# Read as text: JSON numbers would pass through floats and could lose digits.
NUMERIC: dict[str, tuple[str, ...]] = {
    "evaluations": ("overall_score", "reported_score", "pay_monthly_usd_min", "pay_monthly_usd_max"),
    "quarantine": ("server_score",),
}
IDENTITY: dict[str, str] = {"evaluations": "seq", "ingestion_audit": "id"}
# (table, column, referenced table, referenced column), all within one owner.
REFERENCES = [
    ("evaluations", "job_id", "jobs", "id"),
    ("evaluations", "run_id", "automation_runs", "id"),
    ("source_checks", "source_id", "sources", "id"),
    ("source_checks", "run_id", "automation_runs", "id"),
    ("job_sources", "job_id", "jobs", "id"),
    ("job_sources", "source_id", "sources", "id"),
    ("job_sources", "run_id", "automation_runs", "id"),
    ("applications", "job_id", "jobs", "id"),
    ("application_stage_history", "job_id", "applications", "job_id"),
    ("quarantine", "run_id", "automation_runs", "id"),
]
# Rows that can change in place (everything else is append-only). Any write by the import or
# the dashboard changes a count or one of these stamps.
CHANGE_STAMPS = {"jobs": ("id,updated_at", "id.asc"),
                 "applications": ("job_id,updated_at", "job_id.asc"),
                 "sources": ("id,last_checked_at,last_success_at", "id.asc")}
NOT_COVERED = {
    "search_preferences": "not readable by the secret key (by design) and not used by the app; "
                          "preferences live in the private local file, copied into this backup",
}


class BackupError(Exception):
    pass


def _digest(rows: list[dict]) -> str:
    canon = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canon.encode("ascii")).hexdigest()


def _columns(table: str) -> str:
    extra = [f"{c}__text:{c}::text" for c in NUMERIC.get(table, ())]
    return ",".join(["*", *extra])


def _read_table(select, table: str, owner_id: str) -> list[dict]:
    order, _ = TABLES[table]
    rows = select(table, _columns(table), {"owner_id": f"eq.{owner_id}"}, order)
    for r in rows:
        for c in NUMERIC.get(table, ()):
            r[c] = r.pop(f"{c}__text")
    return rows


def watermark(select, owner_id: str) -> str:
    """Fingerprint of the owner's data that changes whenever any row is added or edited."""
    parts = {}
    for table, (order, pk) in TABLES.items():
        parts[table] = len(select(table, ",".join(pk), {"owner_id": f"eq.{owner_id}"}, order))
    for table, (cols, order) in CHANGE_STAMPS.items():
        parts[f"{table}#stamps"] = _digest(select(table, cols, {"owner_id": f"eq.{owner_id}"}, order))
    return _digest([parts])


def take_backup(select, owner_id: str, project: str, preferences: dict | None = None,
                attempts: int = 3, now: datetime | None = None) -> dict:
    """Read every table; retry while the data keeps changing underneath. Returns the document."""
    for _ in range(attempts):
        before = watermark(select, owner_id)
        tables = {t: _read_table(select, t, owner_id) for t in TABLES}
        if watermark(select, owner_id) == before:
            break
    else:
        raise BackupError(f"data kept changing during {attempts} attempts; no backup written. "
                          "Run it again when no import or dashboard change is in progress.")
    doc = {"format": FORMAT, "created_at": (now or datetime.now(UTC)).isoformat(),
           "project": project, "owner_id": owner_id,
           "manifest": {t: {"rows": len(rows), "sha256": _digest(rows)} for t, rows in tables.items()},
           "local_preferences_sha256": _digest([preferences]),
           "not_covered": NOT_COVERED, "local_preferences": preferences, "tables": tables}
    problems = verify(doc)
    if problems:
        raise BackupError("the backup failed its own verification: " + "; ".join(problems[:5]))
    return doc


def verify(doc: dict) -> list[str]:
    """Problems found (empty list = the backup is complete and internally consistent)."""
    if not isinstance(doc, dict) or doc.get("format") not in READABLE_FORMATS:
        return [f"not a {FORMAT} file"]
    problems: list[str] = []
    owner, tables, manifest = doc.get("owner_id"), doc.get("tables") or {}, doc.get("manifest") or {}
    if doc["format"] == FORMAT and doc.get("local_preferences_sha256") != _digest(
            [doc.get("local_preferences")]):
        problems.append("local_preferences: content does not match its SHA-256 (modified or corrupted)")
    for t, (_, pk) in TABLES.items():
        rows = tables.get(t)
        if not isinstance(rows, list):
            problems.append(f"{t}: missing")
            continue
        m = manifest.get(t) or {}
        if m.get("rows") != len(rows):
            problems.append(f"{t}: {len(rows)} rows, manifest says {m.get('rows')}")
        if m.get("sha256") != _digest(rows):
            problems.append(f"{t}: content does not match its SHA-256 (modified or corrupted)")
        if any(r.get("owner_id") != owner for r in rows):
            problems.append(f"{t}: rows of another owner")
        keys = [tuple(r.get(c) for c in pk) for r in rows]
        if len(set(keys)) != len(keys) or any(None in k for k in keys):
            problems.append(f"{t}: duplicate or missing primary key")
    if problems:
        return problems
    for t, col, ref, ref_col in REFERENCES:
        known = {r[ref_col] for r in tables[ref]}
        missing = sum(1 for r in tables[t] if r.get(col) not in known)
        if missing:
            problems.append(f"{t}.{col}: {missing} reference(s) to {ref} rows not in the backup")
    return problems


def file_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _uuid(value: str) -> str:
    import uuid

    return str(uuid.UUID(value))  # raises on anything that is not a UUID: nothing else reaches SQL


def _ident(name: str) -> str:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name):
        raise BackupError(f"unexpected column name in backup: {name[:40]!r}")
    return f'"{name}"'


def restore_sql(doc: dict, source_name: str, owner_id: str | None = None) -> str:
    """One-transaction restore script. Refuses if the target already has data for the owner."""
    problems = verify(doc)
    if problems:
        raise BackupError("backup failed verification; nothing generated: " + "; ".join(problems[:5]))
    old = _uuid(doc["owner_id"])
    owner = _uuid(owner_id or old)
    tables = {t: [{**r, "owner_id": owner} for r in doc["tables"][t]] for t in TABLES}
    payloads = {t: json.dumps(rows, ensure_ascii=True, separators=(",", ":")) for t, rows in tables.items()}
    tag = "ci_" + secrets.token_hex(8)
    while any(f"${tag}$" in p for p in payloads.values()):  # pragma: no cover - 2^-64 odds
        tag = "ci_" + secrets.token_hex(8)
    q = f"${tag}$"
    counts = {t: len(rows) for t, rows in tables.items()}
    lines = [
        "-- Career Intelligence restore script. CONTAINS PRIVATE DATA: keep it in backups/, never",
        "-- commit or share it, and delete it after use.",
        f"-- Source: {source_name} (taken {doc['created_at']}). Owner: {owner}"
        + (" (remapped)" if owner != old else ""),
        "-- Run it once, whole, in the SQL Editor of the target project. It is all-or-nothing:",
        "-- any error (including the safety checks below) rolls everything back.",
        "begin;",
        "do $guard$",
        "begin",
        f"  if not exists (select 1 from auth.users where id = '{owner}') then",
        f"    raise exception 'restore refused: user {owner} does not exist in this project';",
        "  end if;",
        "  if " + "\n     or ".join(f"exists (select 1 from public.{t} where owner_id = '{owner}')"
                                   for t in TABLES) + " then",
        "    raise exception 'restore refused: this project already has Career Intelligence data "
        "for this user. Nothing was changed.';",
        "  end if;",
        "end",
        "$guard$;",
    ]
    lines.append(f"select pg_advisory_xact_lock(hashtextextended("
                 f"'career-intelligence:ingest:' || '{owner}', 0));  -- no import runs meanwhile")
    for t in TABLES:
        if not tables[t]:
            continue
        src = f"jsonb_populate_recordset(null::public.{t}, {q}{payloads[t]}{q}::jsonb)"
        if t in IDENTITY:
            gen = IDENTITY[t]
            cols = ", ".join(_ident(c) for c in sorted(tables[t][0]) if c != gen)
            lines.append(f"insert into public.{t} ({cols})\n  select {cols} from {src} order by {gen};")
        else:
            lines.append(f"insert into public.{t}\n  select * from {src};")
    lines += ["do $check$", "declare n bigint;", "begin"]
    for t, n in counts.items():
        lines += [f"  select count(*) into n from public.{t} where owner_id = '{owner}';",
                  f"  if n <> {n} then raise exception"
                  f" 'restore check failed: {t} has %, expected {n}', n; end if;"]
    lines += ["end", "$check$;", "commit;",
              f"-- Restored rows: {', '.join(f'{t}={n}' for t, n in counts.items())}", ""]
    return "\n".join(lines)

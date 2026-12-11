"""Backup / verify / restore-SQL generation, with an in-memory fake of the Data API.
The full round trip against PostgreSQL is in the isolated check described in README (Backups)."""

import json
import sys
from pathlib import Path

import pytest

from career_intel import backup as bk

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
OWNER = "11111111-2222-4333-8444-555555555555"
RUN, JOB, SRC = ("aaaaaaaa-0000-4000-8000-00000000000" + c for c in "123")


def _db():
    return {
        "automation_runs": [{"id": RUN, "owner_id": OWNER, "run_key": "r1"}],
        "jobs": [{"id": JOB, "owner_id": OWNER, "title": "Head of SEO", "updated_at": "t1"}],
        "sources": [{"id": SRC, "owner_id": OWNER, "name": "Board", "last_checked_at": None,
                     "last_success_at": None}],
        "evaluations": [{"id": "e1", "owner_id": OWNER, "job_id": JOB, "run_id": RUN, "seq": 1,
                         "overall_score": "93.333333333333333333", "reported_score": None,
                         "pay_monthly_usd_min": "4000", "pay_monthly_usd_max": None}],
        "source_checks": [], "job_sources": [{"owner_id": OWNER, "job_id": JOB, "source_id": SRC,
                                              "listing_url": "https://x.example/1", "run_id": RUN}],
        "applications": [{"owner_id": OWNER, "job_id": JOB, "stage": "New", "updated_at": "t1"}],
        "application_stage_history": [{"id": "h1", "owner_id": OWNER, "job_id": JOB}],
        "quarantine": [], "ingestion_audit": [{"id": 1, "owner_id": OWNER}],
    }


class FakeApi:
    """Data API stand-in: numeric columns come back as floats unless cast with ::text."""

    def __init__(self, db):
        self.db, self.calls, self.on_call = db, 0, None

    def select(self, table, columns, filters, order):
        self.calls += 1
        if self.on_call:
            self.on_call(self.calls)
        rows = [r for r in self.db[table] if r["owner_id"] == filters["owner_id"][3:]]
        out = []
        for r in rows:
            row = {}
            for c in columns.split(","):
                if c == "*":
                    row.update({k: (float(v) if k in bk.NUMERIC.get(table, ()) and v else v)
                                for k, v in r.items()})
                elif ":" in c.split("::")[0]:
                    alias, expr = c.split(":", 1)
                    row[alias] = r[expr.split("::")[0]]
                else:
                    row[c] = r[c]
            out.append(row)
        return out


def test_backup_is_complete_exact_and_verified():
    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj", {"version": "p1"})
    assert bk.verify(doc) == []
    ev = doc["tables"]["evaluations"][0]
    assert ev["overall_score"] == "93.333333333333333333" and "overall_score__text" not in ev
    assert doc["local_preferences"] == {"version": "p1"} and "search_preferences" in doc["not_covered"]
    assert {t: m["rows"] for t, m in doc["manifest"].items()} == {t: len(v) for t, v in _db().items()}


def test_backup_rereads_when_data_changes_while_reading():
    api = FakeApi(_db())
    api.on_call = lambda n: n == 14 and api.db["jobs"][0].update(updated_at="t2")
    doc = bk.take_backup(api.select, OWNER, "proj")
    assert doc["tables"]["jobs"][0]["updated_at"] == "t2" and bk.verify(doc) == []


def test_backup_fails_rather_than_writing_a_torn_read():
    api = FakeApi(_db())
    api.on_call = lambda n: api.db["ingestion_audit"].append({"id": 100 + n, "owner_id": OWNER})
    with pytest.raises(bk.BackupError, match="kept changing"):
        bk.take_backup(api.select, OWNER, "proj")


@pytest.mark.parametrize("damage,expected", [
    (lambda d: d["tables"]["jobs"][0].update(title="edited"), "SHA-256"),
    (lambda d: d["manifest"]["jobs"].update(rows=5), "manifest says"),
    (lambda d: d["tables"]["jobs"][0].update(owner_id="someone-else"), "another owner"),
    (lambda d: d["tables"].pop("quarantine"), "quarantine: missing"),
    (lambda d: d.update(format="other"), "not a career-intelligence"),
])
def test_verify_detects_damage(damage, expected):
    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj")
    damage(doc)
    assert any(expected in p for p in bk.verify(doc))


def test_verify_detects_dangling_reference():
    db = _db()
    db["jobs"] = []
    with pytest.raises(bk.BackupError, match="reference"):
        bk.take_backup(FakeApi(db).select, OWNER, "proj")


def test_restore_sql_is_guarded_and_quoted():
    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj")
    sql = bk.restore_sql(doc, "b.json")
    assert sql.startswith("-- Career Intelligence restore script. CONTAINS PRIVATE DATA")
    assert "begin;" in sql and sql.rstrip().splitlines()[-2] == "commit;"
    assert "restore refused: this project already has" in sql and "does not exist" in sql
    # shared generated numbers are issued afresh, in the original order, never copied
    assert "overriding system value" not in sql and "setval" not in sql
    assert '"seq"' not in sql.split("insert into public.evaluations (")[1].split(")")[0]
    assert "order by seq;" in sql and "order by id;" in sql
    assert "pg_advisory_xact_lock(hashtextextended('career-intelligence:ingest:'" in sql
    assert "insert into public.source_checks" not in sql  # empty tables are skipped
    code = "\n".join(ln for ln in sql.lower().splitlines() if not ln.startswith("--"))
    assert not any(w in code for w in ("delete", "truncate", "update ", "drop "))
    tag = sql.split("jsonb_populate_recordset(null::public.automation_runs, ")[1].split("[")[0]
    assert tag.startswith("$ci_") and sql.count(tag) == 2 * sum(1 for t in doc["tables"].values() if t)


def test_restore_sql_refuses_bad_owner_and_damaged_backup():
    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj")
    with pytest.raises(ValueError):
        bk.restore_sql(doc, "b.json", owner_id="x'); drop table public.jobs; --")
    remapped = bk.restore_sql(doc, "b.json", owner_id="99999999-2222-4333-8444-555555555555")
    assert OWNER not in remapped.split("\n", 3)[3]
    doc["tables"]["jobs"][0]["title"] = "edited"
    with pytest.raises(bk.BackupError):
        bk.restore_sql(doc, "b.json")


def test_backup_file_checksum_and_scripts(tmp_path, capsys):
    import backup_supabase
    import restore_supabase

    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj")
    path = backup_supabase.write_backup(doc, tmp_path)
    assert backup_supabase.verify_file(path) == []
    assert backup_supabase.main(["--verify", str(path)]) == 0
    out = tmp_path / "r.sql"
    assert restore_supabase.main([str(path), "--out", str(out)]) == 0 and out.exists()
    path.write_bytes(path.read_bytes().replace(b"\n ", b"\n\t", 1))  # valid JSON, other bytes
    assert any(".sha256" in p for p in backup_supabase.verify_file(path))
    assert backup_supabase.main(["--verify", str(path)]) == 1
    assert restore_supabase.main([str(path), "--out", str(tmp_path / "x.sql")]) == 1
    assert not (tmp_path / "x.sql").exists()
    capsys.readouterr()


def test_backup_output_is_git_ignored():
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "backups/" in gi
    assert json.loads(json.dumps(bk.NOT_COVERED))  # documented gap is serialisable


def test_backup_is_read_only_and_leaves_no_temp_file(tmp_path):
    import backup_supabase

    class SelectOnly:  # any update/rpc attempt would raise AttributeError
        def __init__(self):
            self._api = FakeApi(_db())

        def select(self, *a):
            return self._api.select(*a)

    doc = bk.take_backup(SelectOnly().select, OWNER, "proj")
    path = backup_supabase.write_backup(doc, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [path.name, path.name + ".sha256"]


def test_preferences_are_covered_by_the_checksum():
    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj", {"monthly_usd": 1})
    assert bk.verify(doc) == []
    doc["local_preferences"]["monthly_usd"] = 2
    assert any("local_preferences" in p for p in bk.verify(doc))


def test_version_2_backups_remain_readable():
    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj")
    doc["format"] = "career-intelligence-backup-2"
    del doc["local_preferences_sha256"]
    assert bk.verify(doc) == []


def test_restore_refuses_unexpected_column_names():
    doc = bk.take_backup(FakeApi(_db()).select, OWNER, "proj")
    for t in ("evaluations",):
        doc["tables"][t][0]['x"; drop table public.jobs; --'] = 1
        doc["manifest"][t]["sha256"] = bk._digest(doc["tables"][t])
    with pytest.raises(bk.BackupError, match="unexpected column"):
        bk.restore_sql(doc, "b.json")

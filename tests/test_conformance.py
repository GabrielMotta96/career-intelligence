"""The shared cross-language cases must always equal the Python engine's current results."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _builder():
    spec = importlib.util.spec_from_file_location("build_conformance_cases",
                                                  ROOT / "scripts" / "build_conformance_cases.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_conformance_file_matches_the_engine():
    assert _builder().main(["--check"]) == 0, "rule change without updating conformance/cases.v1.json"


def test_conformance_file_covers_every_rule_family():
    d = json.loads((ROOT / "conformance" / "cases.v1.json").read_text(encoding="utf-8"))
    decisions = {c["expected"]["decision"] for c in d["evaluation"]}
    assert decisions == {"qualified", "review", "rejected", "archived"}
    pay = {c["expected"]["pay_status"] for c in d["evaluation"]}
    assert {"meets", "below", "unknown", "low_confidence_estimate"} <= pay
    assert d["dedup"]["canonical_url"] and d["dedup"]["ats_key"] and d["ranking"]["expected_order"]
    assert {c["expected"].get("status") for c in d["ingest"]} >= {"success", "partial", "failed"}
    assert d["config"] == "config/preferences.example.json"  # never the private preferences


def test_typescript_engine_uses_the_same_schema():
    a = (ROOT / "automations" / "job_batch.schema.v1_1.json").read_bytes()
    b = (ROOT / "supabase" / "functions" / "_shared" / "job_batch.schema.v1_1.json").read_bytes()
    assert a == b, "copy automations/job_batch.schema.v1_1.json to supabase/functions/_shared/"


def test_typescript_unicode_tables_match_this_python():
    spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "gen_ts_unicode_tables.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--check"]) == 0, "run scripts/gen_ts_unicode_tables.py"


def test_conformance_covers_the_new_risk_families():
    d = json.loads((ROOT / "conformance" / "cases.v1.json").read_text(encoding="utf-8"))
    names = " ".join(s["name"] for s in d["scenarios"])
    for family in ("older expired sighting", "replay", "same run_id", "prompt injection", "item errors",
                   "batch-level", "50-job limit", "exact JSON text", "duplicate keys", "lower-case RFC 3339"):
        assert family in names, family
    assert len(d["primitives"]["float_repr"]) >= 300 and d["primitives"]["safe_url"]

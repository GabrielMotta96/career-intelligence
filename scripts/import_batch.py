"""Import job batches into Supabase (secret key; runs only on the owner's computer).

Usage (from the project folder):
  .venv\\Scripts\\python scripts\\import_batch.py --samples --dry-run   # read-only check
  .venv\\Scripts\\python scripts\\import_batch.py --samples             # load the fictional samples
  .venv\\Scripts\\python scripts\\import_batch.py path\\to\\batch.json    # one real batch

Each batch is validated, re-scored and deduplicated by the same engine as the local
dashboard, then saved in ONE database transaction: all of it or none of it.
Re-importing the same run_id changes nothing. Settings come from .env (never printed).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel.config import DEFAULT_PREFERENCES, load_config  # noqa: E402
from career_intel.supabase_client import (  # noqa: E402
    SupabaseError,
    load_dotenv,
    service_client,
    settings_from_env,
)
from career_intel.supabase_store import ingest_to_supabase  # noqa: E402
from career_intel.validation import MAX_BATCH_BYTES  # noqa: E402

SAMPLES = ("batch_mock_001.json", "batch_mock_002.json", "batch_invalid.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="batch JSON files")
    parser.add_argument("--samples", action="store_true", help="import the fictional samples")
    parser.add_argument("--dry-run", action="store_true",
                        help="read from Supabase and show what would be saved; write nothing")
    args = parser.parse_args(argv)

    paths = [Path(f) for f in args.files]
    if args.samples:
        paths += [ROOT / "samples" / name for name in SAMPLES]
    if not paths:
        parser.error("give one or more batch files, or --samples")

    load_dotenv(ROOT / ".env")
    try:
        settings = settings_from_env(need_secret=True)
    except SupabaseError as exc:
        print(f"Cannot start: {exc}")
        return 2
    try:
        config = load_config()
    except (OSError, ValueError, KeyError) as exc:
        print(f"Cannot start: preferences file could not be loaded ({type(exc).__name__}: {exc})")
        return 2
    example = config.version == load_config(DEFAULT_PREFERENCES).version
    if example and args.files and not args.dry_run:
        # Real batches must be scored with the owner's private preferences (real target).
        print("Cannot start: real batches need your private preferences. Set "
              "CI_PREFERENCES_PATH=profile/search_preferences.json in .env "
              "(the example settings are only for --samples and --dry-run).")
        return 2
    project = settings.url.split("//", 1)[1].split(".", 1)[0]
    mode = "DRY RUN (nothing will be written)" if args.dry_run else "WRITE"
    print(f"Supabase project: {project} · mode: {mode} · preferences: "
          f"{'example (illustrative)' if example else 'private'} (version {config.version})")

    client = service_client(settings)
    failures = 0
    try:
        for path in paths:
            raw = path.read_bytes()
            if len(raw) > MAX_BATCH_BYTES:
                print(f"{path.name}: SKIPPED — file larger than {MAX_BATCH_BYTES} bytes")
                failures += 1
                continue
            try:
                result, out = ingest_to_supabase(raw, client, settings.owner_id, config,
                                                 save=not args.dry_run)
            except SupabaseError as exc:
                print(f"{path.name}: NOT SAVED (nothing from this batch was written) — {exc}")
                failures += 1
                continue
            except Exception as exc:  # e.g. data changed while loading: report, keep going
                print(f"{path.name}: UNCERTAIN — unexpected {type(exc).__name__}. Run the same "
                      "command again: a saved batch is recognised and not written twice.")
                failures += 1
                continue
            summary = {k: v for k, v in result.to_dict().items() if k != "persisted_ids"}
            summary["errors"] = len(summary["errors"])
            if out is None:
                note = "nothing to write"
            elif args.dry_run:
                note = ("would write " + ", ".join(f"{k}={len(v)}" for k, v in out.items()
                                                   if isinstance(v, list) and v)
                        + (" + run" if out.get("run") else ""))
            else:
                note = "saved"
            print(f"{path.name}: {json.dumps(summary)} — {note}")
    finally:
        client.close()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

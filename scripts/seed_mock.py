"""Load the fictional sample batches into the local store (data/local_store.json).

Usage:
  .venv\\Scripts\\python scripts\\seed_mock.py            # ingest samples (idempotent)
  .venv\\Scripts\\python scripts\\seed_mock.py --reset    # start from an empty MOCK store

--reset only removes the store file given by --store (default data/local_store.json).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel.config import load_config  # noqa: E402
from career_intel.ingest import ingest_batch  # noqa: E402
from career_intel.repository import Repository  # noqa: E402

SAMPLES = ("batch_mock_001.json", "batch_mock_002.json", "batch_invalid.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", default=str(ROOT / "data" / "local_store.json"))
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    store = Path(args.store)
    if args.reset and store.exists():
        store.unlink()
        print(f"removed {store.name}")

    config = load_config()
    repo = Repository(store)
    for name in SAMPLES:
        raw = (ROOT / "samples" / name).read_bytes()
        result = ingest_batch(raw, repo, config)
        summary = {k: v for k, v in result.to_dict().items() if k not in ("persisted_ids",)}
        summary["errors"] = len(summary["errors"])
        print(f"{name}: {json.dumps(summary)}")


if __name__ == "__main__":
    main()

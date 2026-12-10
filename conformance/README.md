# Conformance cases (cross-language)

`cases.v1.json` holds the reference results of the Python engine for fictional inputs. It covers:
- evaluation: score, gates, pay normalisation and the final decision;
- deduplication keys;
- ranking order;
- whole-batch ingestion, including rediscovery and manual-stage preservation.

**Contract for any other engine** (e.g. the planned TypeScript Edge Function):
- **Exact match required:** load the same config (`config/preferences.example.json`), run every case, and match every value under `expected` exactly.
  - Decimals are compared as strings.
  - The reference uses Python `Decimal` with 28 significant digits and ROUND_HALF_EVEN; scores and pay must be computed in decimal, never binary floating point.
  - The decision threshold is strict (`> 90`).
- **May differ in wording:** values under `advisory`, which are human-readable reasons.
- **Deployment gate:** a deployment is allowed only when 100% of the cases pass, in CI, before every release.

**Keeping one set of rules:**
- The weights, threshold, gate names, languages and pay target are data in the preferences file. They are not code in either engine.
- A change to the Python rules makes `tests/test_conformance.py` fail until `scripts/build_conformance_cases.py` regenerates this file. Commit the code and the fixture together, then port the change and re-run the other engine's conformance run.
- Production uses the private preferences, supplied by `get_config`/the server. These cases use the public illustrative file, which has the same rules with a different salary target.

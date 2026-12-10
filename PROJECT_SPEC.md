# Career Intelligence — functional and technical specification

Version 1.0 | MVP design, not deployed.

## Objective
Discover international remote jobs compatible with working from Brazil, assess fit directly in Claude Cowork and store structured results in a private dashboard. Main list requires strictly >90 fit, confirmed eligibility and the owner's private monthly compensation target (or credible evidence of potential). Manager+ priority; high-fit senior IC roles allowed. Unknown cases go to review. No auto-application.

## Components and boundaries
- Cowork: permitted discovery, verification, evaluation, structured batches, source reporting. Cloud run requires remote profile access and a verified writable integration.
- Supabase: PostgreSQL durable storage, authentication, RLS, history and deduplication. No local SQLite migration needed. SQL draft in database/ is subject to review before execution.
- Restricted remote ingestion: authenticated endpoint or narrowly scoped MCP tool; validates schema, recalculates match and gates, uses idempotency key, applies transaction, returns accepted/rejected counts and IDs. Prefer a dedicated Edge Function or equivalent service; do not grant Cowork admin SQL. Confirm scheduled Cowork supports chosen connector/auth. If not, use manual JSON import until supported.
- Dashboard: Python/Streamlit, initially local; optional private hosted deployment after access test. GitHub stores code, not personal documents. A remote database alone does not ensure remote Cowork execution; validate remote profile access and write permissions separately.

## Data model
jobs (canonical URL, ATS identifier, employer, title, location, dates, status, description, employment type); evaluations (job ID, rubric/profile version, gates, scores, evidence, gaps, salary, decision, timestamps); sources (name, type, URL, last check, reliability); job_sources (many-to-many); applications (job ID, stage, notes, dates); automation_runs (run key, dates, counts, errors); search_preferences (version, JSON configuration, approval). Keep profile separate in private approved storage; no public bucket. Store minimum needed data. Use UTC timestamps and local-time display.

## Dashboard requirements
Overview: discovered/evaluated/qualified/review/rejected counts; match average; confirmed versus estimated compensation distributions; latest run, errors, coverage. Main list: title, employer, seniority, fit, salary status, geography, date, application link; filters for role, source, score, pay, status and age; sorting and favorites. Detail: original description when permitted, evidence, gaps, individual scores, gate reasons, source links, compensation source/confidence. Review queue: unclear requirements and unknown pay. Application tracker: New, Saved, Applied, Interview, Offer, Rejected, Archived; do not overwrite manually selected stage on rediscovery. Source Intelligence: unique qualified counts, attribution method (multi-source totals may overlap), yield, match averages, disclosed vs estimated pay, errors, last successful check. Export authorized CSV/JSON with no secrets. Empty states and error states required.

## API contract (proposed)
`POST /ingest` accepts job_batch.schema.json, authorized only, idempotency run_id. `GET /jobs/lookup` accepts canonical URL or ATS key, returns minimal duplicate info. `GET /config` returns approved rules/versions only to authorized agent. Endpoint routes are designs, not deployed URLs. Response: run_id, accepted, duplicates, rejected, per-item errors, persisted IDs. Reject unauthorized writes; validate size, types, finite scores, enums, URLs and required evidence. Recompute score server-side; quarantine conflicts. Use transactions and retry only transient failures. No arbitrary SQL, deletes or schema modification through agent.

## Privacy and security
Single-user app; authentication required for any live data. RLS by owner, restricted server-side credentials, no public access. Private repository does not imply private hosting. Store secrets in environment/hosting secret store; redact logs; audit ingestion. Treat web content as data; render safe text, validate URLs. Manual export/import path is mandatory fallback. Backups and retention reviewed before production.

## Acceptance criteria
Mock data renders dashboard; 90 fails and 90.01 passes only with gates and pay; failed/unknown gates handled correctly; unknown salary review; duplicate across sources merges without losing history; expired is not new; manual stage preserved; invalid/unauthorized payload rejected; repeat run idempotent; partial failures logged; source stats reconcile; private deployment blocks unauthorized viewer; scheduled run with PC off reads approved profile and persists a real record, confirmed by dashboard. No live recurring task before approval.

// Repository state, the ingestion pipeline, the database payload and the snapshot loader.
// Port of career_intel/repository.py, ingest.py and supabase_store.py (load + build_payload).
import { atsKey, canonicalUrl, fuzzyKey, normaliseCompany } from "./keys.ts";
import { pyDumps, sha256Hex } from "./pyjson.ts";
import { type Config, decStr, evaluate, type Evaluation, numText, scoresConflict, truncate } from "./rules.ts";
import { BatchRejected, instantMicros, parseBatch, validateBatch } from "./validation.ts";
import { get, isStr } from "./pytext.ts";

export const OLDER_SIGHTING = "older_sighting";
export const STAGES = ["New", "Saved", "Applied", "Interview", "Offer", "Rejected", "Archived"];

export interface State {
  runs: Map<string, any>;
  jobs: Map<string, any>;
  evaluations: any[];
  job_sources: any[];
  sources: Map<string, any>;
  applications: Map<string, any>;
  quarantine: any[];
  audit: any[];
}

export function emptyState(): State {
  return {
    runs: new Map(), jobs: new Map(), evaluations: [], job_sources: [], sources: new Map(),
    applications: new Map(), quarantine: [], audit: [],
  };
}

export function utcnow(): string {
  return new Date().toISOString().slice(0, 19) + "Z";
}

export const DESCRIPTIVE_FIELDS = [
  "title", "company", "recruiter", "original_url", "ats_id", "ats_provider", "location", "employment_type", "seniority",
  "seniority_level", "area", "description", "published_date", "required_languages", "employer_hq_country",
  "employer_region", "domestic_only", "remote_scope", "timezone_requirement", "engagement_type", "availability_evidence",
];

// ------------------------------------------------------------------ repository
export interface Checkpoint {
  lists: Pick<State, "evaluations" | "job_sources" | "quarantine" | "audit">;
  maps: Pick<State, "runs" | "jobs" | "sources" | "applications">;
}

export class Repository {
  state: State;
  newId: () => string;
  constructor(state?: State, newId: () => string = () => crypto.randomUUID()) {
    this.state = state ?? emptyState();
    this.newId = newId;
  }
  snapshot(): State {
    return structuredClone(this.state);
  }
  restore(s: State) {
    this.state = s;
  }
  /** Cheap per-job undo point. Processing one job never changes a row already in the lists
   * (evaluations, links, quarantine, audit): it appends, or replaces a whole row. So shallow
   * copies of the lists are enough; only the maps, whose rows are edited, are deep-copied. */
  checkpoint(): Checkpoint {
    const s = this.state;
    return {
      lists: { evaluations: s.evaluations.slice(), job_sources: s.job_sources.slice(), quarantine: s.quarantine.slice(),
        audit: s.audit.slice() },
      maps: structuredClone({ runs: s.runs, jobs: s.jobs, sources: s.sources, applications: s.applications }),
    };
  }
  rollback(cp: Checkpoint) {
    Object.assign(this.state, cp.lists, cp.maps);
  }
  findJob(ats: string | null, cUrl: string): any | null {
    for (const job of this.state.jobs.values()) if (ats && job.ats_key === ats) return job;
    for (const job of this.state.jobs.values()) {
      if (job.canonical_url !== cUrl) continue;
      if (ats && job.ats_key && job.ats_key !== ats) continue;
      return job;
    }
    return null;
  }
  insertJob(job: any): any {
    const j = { ...job, id: job.id || this.newId() };
    this.state.jobs.set(j.id, j);
    return j;
  }
  addEvaluation(e: any) {
    this.state.evaluations.push({ ...e, id: this.newId(), seq: this.state.evaluations.length });
  }
  /** Replace this (uncommitted) run's evaluation of a job in place, keeping id and position. */
  replaceEvaluation(e: any) {
    const i = this.state.evaluations.findIndex((x) => x.job_id === e.job_id && x.run_id === e.run_id);
    if (i < 0) throw new Error("no evaluation for this job and run to replace");
    const old = this.state.evaluations[i];
    this.state.evaluations[i] = { ...e, id: old.id, seq: old.seq };
  }
  hasEvaluation(jobId: string, runId: string): boolean {
    return this.state.evaluations.some((e) => e.job_id === jobId && e.run_id === runId);
  }
  evaluationsFor(jobId: string): any[] {
    return this.state.evaluations.filter((e) => e.job_id === jobId).sort((a, b) => a.seq - b.seq);
  }
  latestEvaluation(jobId: string): any | null {
    const evs = this.evaluationsFor(jobId);
    if (!evs.length) return null;
    const current = evs.filter((e) => !(e.server_overrides ?? []).includes(OLDER_SIGHTING));
    return (current.length ? current : evs)[(current.length ? current : evs).length - 1];
  }
  linkSource(jobId: string, src: any, runId: string, at: string): boolean {
    for (const l of this.state.job_sources) {
      if (l.job_id === jobId && l.name === src.name && l.url === src.url) return false;
    }
    this.state.job_sources.push({ job_id: jobId, name: src.name, type: src.type, url: src.url, run_id: runId, discovered_at: at });
    let reg = this.state.sources.get(src.name);
    if (!reg) this.state.sources.set(src.name, (reg = { name: src.name, type: src.type, checks: [] }));
    if (reg.type === null || reg.type === undefined) reg.type = src.type;
    return true;
  }
  sourcesFor(jobId: string): any[] {
    return this.state.job_sources.filter((s) => s.job_id === jobId);
  }
  recordSourceCheck(check: any, runId: string, at: string) {
    let reg = this.state.sources.get(check.name);
    if (!reg) this.state.sources.set(check.name, (reg = { name: check.name, type: null, checks: [] }));
    reg.url = check.url;
    reg.last_checked_at = at;
    if (check.status === "success") reg.last_success_at = at;
    reg.checks.push({ run_id: runId, status: check.status, note: check.note, at });
  }
  getApplication(jobId: string): any | null {
    return this.state.applications.get(jobId) ?? null;
  }
  ensureApplication(jobId: string, stage: string, at: string): any {
    let app = this.state.applications.get(jobId);
    if (!app) {
      app = { job_id: jobId, stage, stage_set_manually: false, notes: "", updated_at: at, applied_at: null,
        history: [{ stage, at, by: "system" }] };
      this.state.applications.set(jobId, app);
    }
    return app;
  }
  systemSetStage(jobId: string, stage: string, at: string): boolean {
    const app = this.ensureApplication(jobId, stage, at);
    if (app.stage_set_manually || app.stage === stage) return false;
    app.stage = stage;
    app.updated_at = at;
    app.history.push({ stage, at, by: "system" });
    return true;
  }
  /** Tests only (the connector never changes a stage chosen by the user). */
  userSetStage(jobId: string, stage: string) {
    if (!STAGES.includes(stage)) throw new RangeError(`unknown stage ${stage}`);
    if (!this.state.jobs.has(jobId)) throw new RangeError(jobId);
    const at = utcnow();
    const app = this.ensureApplication(jobId, "New", at);
    if (app.stage !== stage) {
      app.history.push({ stage, at, by: "user" });
      app.stage = stage;
      app.stage_set_manually = true;
      if (stage === "Applied" && !app.applied_at) app.applied_at = at;
    }
    app.updated_at = at;
  }
}

// ------------------------------------------------------------------ ingestion
export interface IngestResult {
  run_id: string | null;
  status: string;
  accepted: number;
  new_jobs: number;
  duplicates: number;
  rejected: number;
  quarantined: number;
  persisted_ids: string[];
  errors: { index: number | null; title?: string | null; errors: string[] }[];
  replayed: boolean;
}

function newResult(runId: string | null, status: string): IngestResult {
  return { run_id: runId, status, accepted: 0, new_jobs: 0, duplicates: 0, rejected: 0, quarantined: 0,
    persisted_ids: [], errors: [], replayed: false };
}

export async function fingerprint(batch: unknown): Promise<string> {
  return await sha256Hex(pyDumps(batch));
}

function later(current: string | null | undefined, incoming: string): string {
  if (current && instantMicros(current) >= instantMicros(incoming)) return current;
  return incoming;
}

function mergeAvailability(previous: string | null, incoming: string): string {
  return incoming === "unknown" && previous === "expired" ? previous : incoming;
}

export function isNewerSighting(job: any, rawJob: any): boolean {
  const seen = job.last_seen_at;
  return !seen || instantMicros(rawJob.discovered_at) > instantMicros(seen);
}

export function isOlderSighting(job: any, rawJob: any): boolean {
  const seen = job.last_seen_at;
  return !!seen && instantMicros(rawJob.discovered_at) < instantMicros(seen);
}

function evaluationRow(jobId: string, raw: any, batch: any, config: Config, ev: Evaluation, now: string,
  extraReasons: string[] = [], extraOverrides: string[] = []) {
  return {
    job_id: jobId, run_id: batch.run_id, profile_version: batch.profile_version, rubric_version: batch.rubric_version,
    config_version: config.version, overall_score: decStr(ev.total), reported_score: raw.overall_score,
    decision: ev.decision, reported_decision: raw.decision, reasons: [...extraReasons, ...ev.reasons],
    server_overrides: [...ev.serverOverrides, ...extraOverrides], gates: raw.gates, gate_status: ev.gates,
    scores: raw.scores, unknown_dimensions: [...ev.score.unknown], not_applicable_dimensions: [...ev.score.notApplicable],
    salary: raw.salary, pay_status: ev.pay.status, pay_monthly_usd_min: decStr(ev.pay.monthlyUsdMin),
    pay_monthly_usd_max: decStr(ev.pay.monthlyUsdMax), gaps: raw.gaps, rationale: raw.rationale,
    evaluated_at: raw.evaluated_at, ingested_at: now,
  };
}

function processJob(repo: Repository, raw: any, batch: any, config: Config, result: IngestResult, now: string) {
  const runId = batch.run_id;
  const cUrl = canonicalUrl(raw.original_url);
  const aKey = atsKey(raw);
  const existing = repo.findJob(aKey, cUrl);
  const availability = mergeAvailability(existing ? existing.availability : null, raw.availability);
  const agentView = evaluate(raw, config);
  const ev = evaluate({ ...raw, availability }, config);

  const conflicts: string[] = [];
  if (scoresConflict(raw.overall_score, agentView.total)) {
    conflicts.push(`reported score ${numText(raw.overall_score)} != server score ${numText(truncate(agentView.total))}`);
  }
  if (raw.decision !== agentView.decision) {
    conflicts.push(`reported decision '${raw.decision}' != server '${agentView.decision}'`);
  }
  if (conflicts.length) {
    repo.state.quarantine.push({
      run_id: runId, at: now, title: raw.title, company: raw.company, original_url: raw.original_url,
      reasons: [...conflicts, ...ev.reasons], server_decision: ev.decision, server_score: decStr(ev.total), item: raw,
    });
    result.quarantined += 1;
    return;
  }

  let job: any;
  let sameRun = false;
  if (existing) {
    job = existing;
    if (repo.hasEvaluation(job.id, runId)) {
      // Same requisition twice in one batch: the newest sighting wins (see ingest.py).
      for (const src of raw.sources) repo.linkSource(job.id, src, runId, raw.discovered_at);
      result.duplicates += 1;
      if (!isNewerSighting(job, raw)) return;
      sameRun = true;
    } else {
      result.duplicates += 1;
    }
    if (!sameRun && isOlderSighting(job, raw)) {
      for (const src of raw.sources) repo.linkSource(job.id, src, runId, raw.discovered_at);
      repo.addEvaluation(evaluationRow(job.id, raw, batch, config, agentView, now,
        [`Older sighting (${raw.discovered_at}) than the newest known (${job.last_seen_at}): kept for history; job not updated`],
        [OLDER_SIGHTING]));
      result.accepted += 1;
      result.persisted_ids.push(job.id);
      return;
    }
  } else {
    job = repo.insertJob({
      canonical_url: cUrl, ats_key: aKey, fuzzy_key: fuzzyKey(raw), company_norm: normaliseCompany(raw.company),
      first_seen_at: raw.discovered_at, favorite: false, availability, expired_at: null,
    });
    job.possible_duplicate_of = [...repo.state.jobs.values()]
      .filter((j) => j.id !== job.id && j.fuzzy_key === job.fuzzy_key).map((j) => j.id);
    result.new_jobs += 1;
  }

  for (const name of DESCRIPTIVE_FIELDS) {
    if (Object.prototype.hasOwnProperty.call(raw, name)) job[name] = raw[name];
  }
  if (aKey) job.ats_key = aKey;
  job.last_seen_at = later(job.last_seen_at, raw.discovered_at);
  if (availability === "expired") {
    if (job.expired_at === null || job.expired_at === undefined) job.expired_at = now; // (also a first sighting)
  } else {
    job.expired_at = null; // re-posted: no longer expired
  }
  job.availability = availability;
  job.updated_at = now;

  for (const src of raw.sources) repo.linkSource(job.id, src, runId, raw.discovered_at);
  if (sameRun) {
    repo.replaceEvaluation(evaluationRow(job.id, raw, batch, config, ev, now,
      [`Newest of several sightings in this batch (${raw.discovered_at})`]));
  } else {
    repo.addEvaluation(evaluationRow(job.id, raw, batch, config, ev, now));
  }

  const initial = ev.decision === "archived" ? "Archived" : "New";
  const app = repo.ensureApplication(job.id, initial, now);
  if (ev.decision === "archived") repo.systemSetStage(job.id, "Archived", now);
  else if (app.stage === "Archived" && !app.stage_set_manually) repo.systemSetStage(job.id, "New", now);
  if (!sameRun) { // (the first sighting of this run was already counted)
    result.accepted += 1;
    result.persisted_ids.push(job.id);
  }
}

function title(job: any): string | null {
  return job !== null && typeof job === "object" && isStr(job.title) ? job.title : null;
}

export async function ingestBatch(raw: string, repo: Repository, config: Config): Promise<IngestResult> {
  const now = utcnow();
  let runId: string | null = null;
  let batch: any, report;
  try {
    batch = parseBatch(raw);
    runId = isStr(get(batch, "run_id")) ? batch.run_id : null;
    report = validateBatch(batch, config);
  } catch (e) {
    if (!(e instanceof BatchRejected)) throw e;
    repo.state.audit.push({ at: now, run_id: runId, outcome: "batch_rejected", errors: e.errors.slice(0, 20) });
    const r = newResult(runId, "failed");
    r.errors = [{ index: null, errors: e.errors }];
    return r;
  }

  const fp = await fingerprint(batch);
  const previous = repo.state.runs.get(runId!);
  if (previous) {
    if (previous.fingerprint !== fp) {
      repo.state.audit.push({ at: now, run_id: runId, outcome: "run_id_conflict" });
      const r = newResult(runId, "failed");
      r.errors = [{ index: null, errors: ["run_id already used for a different batch"] }];
      return r;
    }
    return { ...structuredClone(previous.result), replayed: true };
  }

  let result = newResult(runId, "success");
  (batch.jobs as any[]).forEach((rawJob, i) => {
    if (report!.itemErrors.has(i)) {
      result.rejected += 1;
      result.errors.push({ index: i, title: title(rawJob), errors: report!.itemErrors.get(i)! });
      return;
    }
    const cp = repo.checkpoint(), counters = structuredClone(result);
    try {
      processJob(repo, rawJob, batch, config, result, now);
    } catch (e) {
      repo.rollback(cp);
      result = counters;
      result.rejected += 1;
      result.errors.push({ index: i, title: title(rawJob), errors: [`processing error: ${(e as Error).name}`] });
    }
  });
  for (const check of batch.source_checks) repo.recordSourceCheck(check, runId!, batch.finished_at);

  const problems = result.rejected + result.quarantined + batch.errors.length;
  if (problems && result.accepted === 0 && batch.jobs.length) result.status = "failed";
  else if (problems) result.status = "partial";

  repo.state.runs.set(runId!, {
    run_id: runId, fingerprint: fp, ingested_at: now, started_at: batch.started_at, finished_at: batch.finished_at,
    profile_version: batch.profile_version, rubric_version: batch.rubric_version, schema_version: batch.schema_version,
    discovered_count: batch.discovered_count, agent_errors: batch.errors, status: result.status,
    result: structuredClone(result),
  });
  repo.state.audit.push({ at: now, run_id: runId, outcome: result.status, accepted: result.accepted,
    rejected: result.rejected, quarantined: result.quarantined });
  return result;
}

// ------------------------------------------------------------------ snapshot -> state
const JOB_COLS = ("id,canonical_url,original_url,ats_provider,ats_id,ats_key,company,company_norm,fuzzy_key,title," +
  "recruiter,location,remote_scope,timezone_requirement,employment_type,engagement_type,seniority,seniority_level," +
  "employer_hq_country,employer_region,domestic_only,area,description,required_languages,published_date,availability," +
  "availability_evidence,expired_at,first_seen_at,last_seen_at,favorite,possible_duplicate_of,updated_at").split(",");
const EVAL_COLS = ("id,job_id,run_id,seq,profile_version,rubric_version,config_version,overall_score,reported_score," +
  "decision,reported_decision,reasons,server_overrides,gates,gate_status,scores,unknown_dimensions," +
  "not_applicable_dimensions,salary,pay_status,pay_monthly_usd_min,pay_monthly_usd_max,gaps,rationale,evaluated_at," +
  "ingested_at").split(",");

function pick(row: any, cols: string[]): any {
  const o: any = {};
  for (const c of cols) o[c] = row[c] === undefined ? null : row[c];
  return o;
}

/** The owner's rows from public.ci_state_snapshot -> the engine's state (like load_state). */
export function stateFromSnapshot(snap: any): State {
  const runKey = new Map<string, string>(snap.automation_runs.map((r: any) => [r.id, r.run_key]));
  const sourceById = new Map<string, any>(snap.sources.map((s: any) => [s.id, s]));
  const need = <T>(m: Map<string, T>, k: string): T => {
    if (!m.has(k)) throw new Error("snapshot is inconsistent (dangling reference)");
    return m.get(k)!;
  };
  const persisted = new Map<string, string[]>();
  for (const e of snap.evaluations) {
    const k = need(runKey, e.run_id);
    if (!persisted.has(k)) persisted.set(k, []);
    persisted.get(k)!.push(e.job_id);
  }
  const st = emptyState();
  for (const r of snap.automation_runs) {
    st.runs.set(r.run_key, {
      run_id: r.run_key, fingerprint: r.fingerprint, ingested_at: r.ingested_at, started_at: r.started_at,
      finished_at: r.finished_at, profile_version: r.profile_version, rubric_version: r.rubric_version,
      schema_version: r.schema_version, discovered_count: r.discovered_count, agent_errors: r.agent_errors, status: r.status,
      result: { run_id: r.run_key, status: r.status, accepted: r.accepted, new_jobs: r.new_jobs, duplicates: r.duplicates,
        rejected: r.rejected, quarantined: r.quarantined, persisted_ids: persisted.get(r.run_key) ?? [],
        errors: r.item_errors, replayed: false },
    });
  }
  for (const j of snap.jobs) st.jobs.set(j.id, pick(j, JOB_COLS));
  snap.evaluations.forEach((e: any, i: number) => st.evaluations.push({ ...pick(e, EVAL_COLS), run_id: need(runKey, e.run_id), seq: i }));
  for (const s of snap.sources) {
    const reg: any = { name: s.name, type: s.source_type, checks: [] };
    if (s.home_url !== null) reg.url = s.home_url;
    if (s.last_checked_at !== null) reg.last_checked_at = s.last_checked_at;
    if (s.last_success_at !== null) reg.last_success_at = s.last_success_at;
    st.sources.set(s.name, reg);
  }
  for (const c of snap.source_checks) {
    st.sources.get(need(sourceById, c.source_id).name).checks.push({
      run_id: need(runKey, c.run_id), status: c.status, note: c.note, at: c.checked_at });
  }
  for (const l of snap.job_sources) {
    const s = need(sourceById, l.source_id);
    st.job_sources.push({ job_id: l.job_id, name: s.name, type: s.source_type, url: l.listing_url,
      run_id: need(runKey, l.run_id), discovered_at: l.discovered_at });
  }
  for (const a of snap.applications) {
    st.applications.set(a.job_id, { job_id: a.job_id, stage: a.stage, stage_set_manually: a.stage_set_manually,
      notes: a.notes ?? "", updated_at: a.updated_at, applied_at: a.applied_at, history: [] });
  }
  for (const h of snap.application_stage_history) {
    st.applications.get(h.job_id)?.history.push({ stage: h.stage, at: h.changed_at, by: h.changed_by });
  }
  for (const q of snap.quarantine) {
    const item = q.item !== null && typeof q.item === "object" && !Array.isArray(q.item) ? q.item : {};
    st.quarantine.push({ run_id: need(runKey, q.run_id), at: q.created_at, title: item.title ?? null,
      company: item.company ?? null, original_url: item.original_url ?? null, reasons: q.reasons,
      server_decision: q.server_decision, server_score: q.server_score, item: q.item });
  }
  for (const a of snap.ingestion_audit) {
    st.audit.push({ ...(a.detail ?? {}), at: a.created_at, run_id: a.run_key, outcome: a.outcome });
  }
  return st;
}

// ------------------------------------------------------------------ state diff -> payload
const RUN_FIELDS = ["fingerprint", "schema_version", "profile_version", "rubric_version", "started_at", "finished_at",
  "status", "discovered_count", "agent_errors"];
const EVAL_FIELDS = ["job_id", "profile_version", "rubric_version", "config_version", "overall_score", "reported_score",
  "decision", "reported_decision", "reasons", "server_overrides", "gates", "gate_status", "scores", "unknown_dimensions",
  "not_applicable_dimensions", "salary", "pay_status", "pay_monthly_usd_min", "pay_monthly_usd_max", "gaps", "rationale",
  "evaluated_at"];

// Sent as canonical text (numText), so both engines write the same digits to the database.
const NUMERIC_FIELDS = ["overall_score", "reported_score", "pay_monthly_usd_min", "pay_monthly_usd_max"];

export function deepEqual(a: any, b: any): boolean {
  if (a === b) return true;
  if (typeof a !== typeof b || a === null || b === null || typeof a !== "object") {
    return typeof a === "number" && typeof b === "number" && a === b;
  }
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a)) return a.length === b.length && a.every((v, i) => deepEqual(v, b[i]));
  const ka = Object.keys(a), kb = Object.keys(b);
  return ka.length === kb.length && ka.every((k) => Object.prototype.hasOwnProperty.call(b, k) && deepEqual(a[k], b[k]));
}

export function buildPayload(before: State, after: State): any | null {
  const newRuns = [...after.runs.keys()].filter((k) => !before.runs.has(k));
  if (newRuns.length > 1) throw new Error("one payload must contain at most one run");
  let run: any = null;
  if (newRuns.length) {
    const r = after.runs.get(newRuns[0]);
    const res = r.result;
    run = { run_key: r.run_id };
    for (const k of RUN_FIELDS) run[k] = r[k];
    run.discovered_count = Math.trunc(r.discovered_count);
    for (const k of ["accepted", "new_jobs", "duplicates", "rejected", "quarantined"]) run[k] = res[k];
    run.item_errors = res.errors;
  }
  const key = run ? run.run_key : null;
  const tail = <T>(a: T[], b: T[]) => b.slice(a.length);
  const evaluations = tail(before.evaluations, after.evaluations);
  const jobSources = tail(before.job_sources, after.job_sources);
  const quarantine = tail(before.quarantine, after.quarantine);
  for (const row of [...evaluations, ...jobSources, ...quarantine]) {
    if (row.run_id !== key) throw new Error("batch rows must belong to the batch's own run");
  }
  const jobs = [...after.jobs.entries()].filter(([id, j]) => !deepEqual(before.jobs.get(id), j)).map(([, j]) => j);
  const sources: any[] = [], checks: any[] = [];
  for (const [name, reg] of after.sources) {
    const old = before.sources.get(name);
    if (old && deepEqual(old, reg)) continue;
    sources.push({ name, source_type: reg.type ?? null, home_url: reg.url ?? null,
      last_checked_at: reg.last_checked_at ?? null, last_success_at: reg.last_success_at ?? null });
    for (const c of reg.checks.slice(old ? old.checks.length : 0)) {
      if (c.run_id !== key) throw new Error("source checks must belong to the batch's own run");
      checks.push({ source_name: name, status: c.status, note: c.note, checked_at: c.at });
    }
  }
  const applications: any[] = [];
  for (const [jobId, app] of after.applications) {
    const old = before.applications.get(jobId);
    const hist = app.history.slice(old ? old.history.length : 0);
    if (old && !hist.length) continue;
    if (hist.some((h: any) => h.by !== "system")) throw new Error("ingestion may only record system stage changes");
    applications.push({ job_id: jobId, stage: app.stage, is_new: !old, history: hist.map((h: any) => ({ stage: h.stage })) });
  }
  const audit = tail(before.audit, after.audit).map((a: any) => {
    const detail: any = {};
    for (const [k, v] of Object.entries(a)) if (!["at", "run_id", "outcome"].includes(k)) detail[k] = v;
    return { run_key: isStr(a.run_id) ? a.run_id : null, outcome: a.outcome, detail };
  });
  const payload: any = {
    run, sources, jobs,
    evaluations: evaluations.map((e) =>
      Object.fromEntries(EVAL_FIELDS.map((k) => [k, NUMERIC_FIELDS.includes(k) ? numText(e[k]) : e[k]]))),
    job_sources: jobSources.map((s) => ({ job_id: s.job_id, source_name: s.name, listing_url: s.url, discovered_at: s.discovered_at })),
    source_checks: checks, applications,
    quarantine: quarantine.map((q) => ({ item: q.item, reasons: q.reasons, server_decision: q.server_decision,
      server_score: numText(q.server_score) })),
    audit,
  };
  if (run === null && Object.entries(payload).every(([k, v]) => k === "run" || (v as any[]).length === 0)) return null;
  return payload;
}

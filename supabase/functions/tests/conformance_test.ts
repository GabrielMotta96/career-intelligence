// Python <-> TypeScript equivalence: every case in conformance/cases.v1.json must match.
// Run: deno test --allow-read supabase/functions/tests/
import { assertEquals } from "@std/assert";
import { atsKey, canonicalUrl, fuzzyKey, rank } from "../_shared/engine/keys.ts";
import { cmpCodePoints } from "../_shared/engine/pytext.ts";
import { configFromDict, dec, decStr, evaluate, formatScore, numText } from "../_shared/engine/rules.ts";
import { ingestBatch, OLDER_SIGHTING, Repository } from "../_shared/engine/ingest.ts";

const ROOT = new URL("../../../", import.meta.url);
const read = (p: string) => Deno.readTextFileSync(new URL(p, ROOT));
const cases = JSON.parse(read("conformance/cases.v1.json"));
const cfg = configFromDict(JSON.parse(read(cases.config)));

/** Decimal strings compare by value (Python keeps trailing zeros, decimal.js does not). */
const num = (v: string | null) => (v === null ? null : dec(v).toFixed());

function cmpList(a: any[], b: any[]): number {
  for (let i = 0; i < Math.min(a.length, b.length); i++) {
    const x = a[i], y = b[i];
    if (x === y) continue;
    if (x === null) return -1;
    if (y === null) return 1;
    if (typeof x === "string" && typeof y === "string") return cmpCodePoints(x, y);
    return x < y ? -1 : 1;
  }
  return a.length - b.length;
}

Deno.test("conformance: config", () => {
  assertEquals(cfg.version, cases.config_version);
});

for (const c of cases.evaluation) {
  Deno.test(`conformance: evaluation: ${c.name}`, () => {
    const ev = evaluate(c.job, cfg);
    const e = c.expected;
    assertEquals(
      {
        decision: ev.decision, total: num(decStr(ev.total)), total_display: formatScore(ev.total), gates: ev.gates,
        pay_status: ev.pay.status, pay_monthly_usd_min: num(decStr(ev.pay.monthlyUsdMin)),
        pay_monthly_usd_max: num(decStr(ev.pay.monthlyUsdMax)), unknown_dimensions: ev.score.unknown,
        not_applicable_dimensions: ev.score.notApplicable,
      },
      { ...e, total: num(e.total), pay_monthly_usd_min: num(e.pay_monthly_usd_min), pay_monthly_usd_max: num(e.pay_monthly_usd_max) },
    );
    // stored in every evaluation, so the exact text must match too
    assertEquals({ reasons: ev.reasons, server_overrides: ev.serverOverrides }, c.advisory);
  });
}

Deno.test("conformance: dedup keys", () => {
  for (const c of cases.dedup.canonical_url) assertEquals(canonicalUrl(c.input), c.expected, c.input);
  for (const c of cases.dedup.ats_key) assertEquals(atsKey(c.input), c.expected, JSON.stringify(c.input));
  for (const c of cases.dedup.fuzzy_key) assertEquals(fuzzyKey(c.input), c.expected, JSON.stringify(c.input));
});

Deno.test("conformance: ranking", () => {
  assertEquals(rank(cases.ranking.rows).map((r: any) => r.id), cases.ranking.expected_order);
});

function evalRows(repo: Repository) {
  return repo.state.evaluations.map((e) => [repo.state.jobs.get(e.job_id).title, e.decision, num(e.overall_score)])
    .sort(cmpList);
}

for (const c of cases.ingest) {
  Deno.test(`conformance: ingest: ${c.name}`, async () => {
    const repo = new Repository();
    if (c.batch_file) {
      const res = await ingestBatch(read(c.batch_file), repo, cfg);
      const e = c.expected;
      assertEquals(
        { status: res.status, accepted: res.accepted, new_jobs: res.new_jobs, duplicates: res.duplicates,
          rejected: res.rejected, quarantined: res.quarantined, item_errors: res.errors.length, evaluations: evalRows(repo) },
        { ...e, evaluations: e.evaluations.map((r: any[]) => [r[0], r[1], num(r[2])]).sort(cmpList) },
      );
    } else {
      await ingestBatch(c.first_batch, repo, cfg);
      const [jid] = repo.state.jobs.keys();
      repo.userSetStage(jid, "Applied");
      const res = await ingestBatch(JSON.stringify(c.batch), repo, cfg);
      assertEquals(
        { duplicates: res.duplicates, new_jobs: res.new_jobs, stage: repo.getApplication(jid).stage,
          evaluations_for_job: repo.evaluationsFor(jid).length, latest_decision: repo.latestEvaluation(jid).decision },
        c.expected,
      );
    }
  });
}

function summary(repo: Repository) {
  const jobs = [...repo.state.jobs.entries()].map(([jid, j]) => {
    const app = repo.getApplication(jid) ?? {};
    return {
      title: j.title ?? null, canonical_url: j.canonical_url, ats_key: j.ats_key ?? null, availability: j.availability,
      first_seen_at: j.first_seen_at, last_seen_at: j.last_seen_at ?? null, expired: j.expired_at != null,
      possible_duplicates: (j.possible_duplicate_of ?? []).length, stage: app.stage ?? null,
      stage_set_manually: app.stage_set_manually ?? null,
      stage_history: (app.history ?? []).map((h: any) => `${h.stage}/${h.by}`),
      sources: repo.sourcesFor(jid).map((s) => [s.name, s.url, s.run_id]).sort(cmpList),
      evaluations: repo.evaluationsFor(jid).map((e) => [e.run_id, e.decision, num(e.overall_score), e.pay_status,
        e.server_overrides.includes(OLDER_SIGHTING), e.reasons, e.server_overrides,
        ["overall_score", "reported_score", "pay_monthly_usd_min", "pay_monthly_usd_max"].map((k) => numText(e[k]))]),
      latest_run: repo.latestEvaluation(jid)?.run_id ?? null,
    };
  });
  return {
    jobs,
    quarantine: repo.state.quarantine.map((q) => [q.run_id, q.title, q.server_decision, num(q.server_score), q.reasons,
      numText(q.server_score)]),
    runs: [...repo.state.runs.values()].map((r) => [r.run_id, r.fingerprint, r.status]).sort(cmpList),
    sources: [...repo.state.sources.entries()].map(([n, s]) => [n, s.type ?? null, s.checks.length]).sort(cmpList),
  };
}

function normaliseExpected(f: any) {
  return {
    ...f,
    jobs: f.jobs.map((j: any) => ({ ...j, evaluations: j.evaluations.map((e: any[]) => [e[0], e[1], num(e[2]), ...e.slice(3)]) })),
    quarantine: f.quarantine.map((q: any[]) => [q[0], q[1], q[2], num(q[3]), ...q.slice(4)]),
  };
}

for (const sc of cases.scenarios) {
  Deno.test(`conformance: scenario: ${sc.name}`, async () => {
    const repo = new Repository();
    for (const [i, step] of sc.steps.entries()) {
      if (step.op === "set_stage") {
        repo.userSetStage([...repo.state.jobs.keys()][step.job_index], step.stage);
        continue;
      }
      const res = await ingestBatch(step.raw, repo, cfg);
      assertEquals(
        { status: res.status, accepted: res.accepted, new_jobs: res.new_jobs, duplicates: res.duplicates,
          rejected: res.rejected, quarantined: res.quarantined, replayed: res.replayed,
          item_error_indexes: res.errors.map((e) => e.index) },
        step.expected, `step ${i}`,
      );
    }
    assertEquals(summary(repo), normaliseExpected(sc.expected_final));
  });
}

// ------------------------------------------------------------------ primitives
import { parse, pyDumps, pyFloatRepr } from "../_shared/engine/pyjson.ts";
import { normaliseCompany, normaliseText, safeUrl } from "../_shared/engine/keys.ts";
import { isDate, isDateTime, isUri } from "../_shared/engine/validation.ts";
import { languageCodes } from "../_shared/engine/rules.ts";

const P = cases.primitives;
Deno.test("conformance: Python float repr", () => {
  for (const c of P.float_repr) assertEquals(pyFloatRepr(Number(c.lexeme)), c.expected, c.lexeme);
});
Deno.test("conformance: json.dumps(sort_keys, ensure_ascii=False)", () => {
  for (const c of P.dumps) assertEquals(pyDumps(parse(c.text)), c.expected, c.text);
});
Deno.test("conformance: safe_url", () => {
  for (const c of P.safe_url) assertEquals(safeUrl(c.input) !== null, c.expected, JSON.stringify(c.input));
});
Deno.test("conformance: schema formats", () => {
  const f: Record<string, (s: string) => boolean> = { "date-time": isDateTime, date: isDate, uri: isUri };
  for (const c of P.formats) assertEquals(f[c.format](c.input), c.expected, `${c.format} ${JSON.stringify(c.input)}`);
});
Deno.test("conformance: text folding", () => {
  for (const c of P.fold) {
    assertEquals(normaliseCompany(c.input), c.company, JSON.stringify(c.input));
    assertEquals(normaliseText(c.input), c.text, JSON.stringify(c.input));
  }
});
Deno.test("conformance: language labels", () => {
  for (const c of P.language_codes) assertEquals([...languageCodes(c.input)].sort(), c.expected, c.input);
});

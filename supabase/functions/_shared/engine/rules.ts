// Configuration, fit score, pay assessment and the decision engine.
// Port of career_intel/config.py, scoring.py, compensation.py and decision.py.
// All arithmetic is exact decimal (28 significant digits, ROUND_HALF_EVEN), as in Python.
import { Decimal as DecimalBase } from "decimal.js";
import { PY_SPACE } from "./unicode_tables.ts";
import { cmpCodePoints, get, isStr, pyLower, pyStrip, pyUpper, RE_LETTER_RUN, truthy } from "./pytext.ts";

export const Decimal = DecimalBase.clone({ precision: 28, rounding: DecimalBase.ROUND_HALF_EVEN, toExpNeg: -7, toExpPos: 21 });
export type Dec = InstanceType<typeof Decimal>;

/** Decimal(str(value)) for a JSON number (shortest repr = Python's str(float)). */
export function dec(value: number | string): Dec {
  if (typeof value === "boolean") throw new TypeError("boolean is not a score");
  return new Decimal(typeof value === "number" ? String(value) : value);
}

/** str(Decimal) without exponent notation (values compare equal to Python's). */
export function decStr(d: Dec | null): string | null {
  return d === null ? null : d.toFixed();
}

/** num_text: canonical plain text of a number ("95", "93.5", "0.0000001"), as both engines store it. */
export function numText(v: Dec | number | string | null | undefined): string | null {
  if (v === null || v === undefined) return null;
  const d = v instanceof Decimal ? v : dec(v as number | string);
  return d.isZero() ? "0" : d.toFixed();
}

// ------------------------------------------------------------------ config
export const DIMENSIONS = ["experience", "hard_skills", "responsibilities", "seniority", "tools", "education"] as const;

export interface Config {
  version: string;
  weights: Record<string, Dec>;
  threshold: Dec;
  targetMonthlyUsd: Dec;
  allowedLanguages: Set<string>;
  maxJobsPerRun: number;
  seniorityPriority: string[];
}

export class ConfigError extends Error {}

export function configFromDict(data: any): Config {
  if (data === null || typeof data !== "object" || Array.isArray(data)) throw new ConfigError("config must be an object");
  const weights = get(data, "weights");
  if (!weights || typeof weights !== "object") throw new ConfigError("weights missing");
  const missing = DIMENSIONS.filter((d) => get(weights, d) === undefined);
  if (missing.length) throw new ConfigError(`weights missing dimensions: ${missing.join(", ")}`);
  for (const d of DIMENSIONS) {
    const w = get(weights, d);
    if (typeof w !== "number" || !Number.isFinite(w) || w < 0) throw new ConfigError("weights must be non-negative numbers");
  }
  const salary = get(data, "salary");
  if (!salary || typeof salary !== "object") throw new ConfigError("salary missing");
  const currency = pyUpper(String(get(salary, "currency") ?? "USD"));
  if (currency !== "USD") throw new ConfigError("salary.target_monthly must be in USD");
  const target = get(salary, "target_monthly");
  if (typeof target !== "number" || !Number.isFinite(target) || target <= 0) {
    throw new ConfigError("salary.target_monthly must be a positive number");
  }
  const thr = get(data, "minimum_match_exclusive") ?? 90;
  if (typeof thr !== "number" || !Number.isFinite(thr) || thr < 90) {
    throw new ConfigError("minimum_match_exclusive below 90 is not allowed");
  }
  const langs = get(data, "allowed_required_languages") ?? [];
  if (!Array.isArray(langs) || !langs.every(isStr)) throw new ConfigError("allowed_required_languages must be strings");
  const maxJobs = get(get(data, "automation") ?? {}, "max_jobs_per_run") ?? 50;
  if (typeof maxJobs !== "number" || !Number.isInteger(maxJobs) || maxJobs < 1) {
    throw new ConfigError("automation.max_jobs_per_run must be a positive integer");
  }
  const version = get(data, "version");
  return {
    version: version === undefined ? "unknown" : String(version),
    weights: Object.fromEntries(DIMENSIONS.map((d) => [d, dec(get(weights, d))])),
    threshold: dec(thr),
    targetMonthlyUsd: dec(target),
    allowedLanguages: new Set(langs.map((x: string) => pyLower(x))),
    maxJobsPerRun: maxJobs,
    seniorityPriority: Array.isArray(get(data, "seniority_priority")) ? get(data, "seniority_priority") : [],
  };
}

// ------------------------------------------------------------------ scoring
export const NA_ALLOWED = new Set(["tools", "education"]);
const SCORE_TOLERANCE = new Decimal("0.01");
const DEFAULT_THRESHOLD = new Decimal(90);

export interface ScoreResult {
  total: Dec | null;
  applicable: string[];
  notApplicable: string[];
  unknown: string[];
  unsupported: string[];
}

export function computeScore(scores: any, config: Config): ScoreResult {
  const applicable: string[] = [], na: string[] = [], unknown: string[] = [], unsupported: string[] = [];
  let weighted = new Decimal(0), weightSum = new Decimal(0);
  for (const dim of DIMENSIONS) {
    const item = truthy(get(scores, dim)) ? get(scores, dim) : {};
    const weight = config.weights[dim];
    if (get(item, "not_applicable") === true && NA_ALLOWED.has(dim)) {
      na.push(dim);
      continue;
    }
    const raw = get(item, "score");
    let value: Dec;
    if (raw === undefined || raw === null) {
      unknown.push(dim);
      value = new Decimal(0);
    } else {
      value = dec(raw);
      if (!value.isFinite() || value.lt(0) || value.gt(100)) throw new RangeError(`score for ${dim} out of range: ${raw}`);
      const ev = get(item, "evidence");
      const evidence = (truthy(ev) ? ev : []).filter((e: unknown) => isStr(e) && pyStrip(e) !== "");
      if (value.gt(0) && evidence.length === 0) unsupported.push(dim);
    }
    applicable.push(dim);
    weighted = weighted.plus(value.times(weight));
    weightSum = weightSum.plus(weight);
  }
  const total = weightSum.gt(0) ? weighted.div(weightSum) : null;
  return { total, applicable, notApplicable: na, unknown, unsupported };
}

export function passesThreshold(total: Dec | null, config: Config): boolean {
  return total !== null && total.gt(config.threshold);
}

export function truncate(total: Dec | null, places = 2): Dec | null {
  return total === null ? null : total.toDecimalPlaces(places, Decimal.ROUND_DOWN);
}

export function formatScore(total: Dec | number | string | null, threshold: Dec = DEFAULT_THRESHOLD): string {
  if (total === null) return "—";
  const value = total instanceof Decimal ? total : dec(total as number | string);
  const shown = truncate(value)!;
  if (value.gt(threshold) && shown.lte(threshold)) {
    const fine = truncate(value, 6)!;
    return fine.gt(threshold) ? fine.toFixed() : `> ${threshold.toFixed()}`;
  }
  return shown.toFixed(2);
}

export function scoresConflict(reported: unknown, computed: Dec | null): boolean {
  if (reported === null || reported === undefined) return false;
  if (computed === null) return true;
  return dec(reported as number).minus(computed).abs().gt(SCORE_TOLERANCE);
}

// ------------------------------------------------------------------ compensation
export const MEETS = "meets", CREDIBLE = "credible_potential", BELOW = "below", BELOW_NEGOTIABLE = "below_negotiable";
export const LOW_CONFIDENCE = "low_confidence_estimate", UNSUPPORTED = "unsupported";
export const ESTIMATE_BELOW = "estimate_below_target", UNKNOWN = "unknown";
const PAY_REVIEW = new Set([UNKNOWN, LOW_CONFIDENCE, BELOW_NEGOTIABLE, UNSUPPORTED, ESTIMATE_BELOW]);

export interface PayAssessment {
  status: string;
  monthlyUsdMin: Dec | null;
  monthlyUsdMax: Dec | null;
  reason: string;
}

function d(v: unknown): Dec | null {
  return v === undefined || v === null ? null : dec(v as number);
}

export function toMonthly(amount: unknown, period: unknown, weeklyHours: unknown): Dec | null {
  const a = d(amount);
  if (a === null || period === undefined || period === null) return null;
  if (period === "month") return a;
  if (period === "year") return a.div(12);
  if (period === "week") return a.times(52).div(12);
  if (period === "hour") {
    const h = d(weeklyHours);
    if (h === null || h.lte(0)) return null;
    return a.times(h).times(52).div(12);
  }
  return null;
}

function text(v: unknown): string {
  return isStr(v) ? pyStrip(v) : "";
}

export function monthlyUsdRange(salary: any): [Dec | null, Dec | null] {
  const currency = pyUpper(text(get(salary, "currency")));
  if (!currency) return [null, null];
  const period = get(salary, "period"), hours = get(salary, "weekly_hours");
  const lo = toMonthly(get(salary, "minimum"), period, hours);
  const hi = toMonthly(get(salary, "maximum"), period, hours);
  if (currency === "USD") return [lo, hi];
  const fx = d(get(salary, "fx_rate"));
  if (fx === null || fx.lte(0) || !text(get(salary, "fx_rate_source")) || !truthy(get(salary, "fx_rate_date"))) {
    return [null, null];
  }
  return [lo !== null ? lo.times(fx) : null, hi !== null ? hi.times(fx) : null];
}

export function assessPay(salary: any, config: Config): PayAssessment {
  const kind = get(salary, "kind") ?? "unknown";
  const pa = (status: string, lo: Dec | null, hi: Dec | null, reason: string) => ({
    status, monthlyUsdMin: lo, monthlyUsdMax: hi, reason,
  });
  if (kind === "unknown") return pa(UNKNOWN, null, null, "Compensation not disclosed");
  const [lo, hi] = monthlyUsdRange(salary);
  if (lo === null && hi === null) return pa(UNKNOWN, null, null, "Compensation could not be normalised to monthly USD");
  const hasEvidence = !!text(get(salary, "evidence"));
  const hasSource = !!text(get(salary, "source_url"));
  if (kind === "estimated") {
    const conf = get(salary, "confidence");
    if (conf !== "medium" && conf !== "high") return pa(LOW_CONFIDENCE, lo, hi, "Estimate has low/unknown confidence");
    if (!(hasEvidence && hasSource)) return pa(UNSUPPORTED, lo, hi, "Estimate lacks evidence quote and source URL");
  } else if (!(hasEvidence || hasSource)) {
    return pa(UNSUPPORTED, lo, hi, "Disclosed pay lacks evidence quote or source URL");
  }
  const target = config.targetMonthlyUsd;
  const floor = lo !== null ? lo : hi!;
  const ceiling = hi !== null ? hi : lo!;
  const label = kind === "estimated" ? "Estimated" : "Disclosed";
  if (lo !== null && floor.gte(target)) return pa(MEETS, lo, hi, `${label} pay meets target`);
  if (ceiling.gte(target)) return pa(CREDIBLE, lo, hi, `${label} range reaches target`);
  if (kind === "estimated") return pa(ESTIMATE_BELOW, lo, hi, "Estimated pay below target (not confirmed)");
  if (text(get(salary, "negotiable_evidence"))) {
    return pa(BELOW_NEGOTIABLE, lo, hi, `${label} pay below target; negotiability documented`);
  }
  return pa(BELOW, lo, hi, `${label} pay below target`);
}

// ------------------------------------------------------------------ decision
export const GATES = ["geography", "language", "authorization", "attendance", "mandatory_qualifications"] as const;

const LANGUAGE_NAMES: Record<string, string> = {
  "english": "en", "inglês": "en", "ingles": "en",
  "portuguese": "pt", "português": "pt", "portugues": "pt",
  "spanish": "es", "español": "es", "espanol": "es", "espanhol": "es", "castellano": "es",
  "french": "fr", "german": "de", "deutsch": "de", "italian": "it", "dutch": "nl",
  "japanese": "ja", "chinese": "zh", "mandarin": "zh", "cantonese": "zh", "korean": "ko",
  "russian": "ru", "polish": "pl", "turkish": "tr", "arabic": "ar", "hindi": "hi",
  "indonesian": "id", "swedish": "sv", "danish": "da", "norwegian": "no", "finnish": "fi",
  "hebrew": "he", "greek": "el", "czech": "cs", "romanian": "ro", "hungarian": "hu",
  "ukrainian": "uk", "vietnamese": "vi", "thai": "th", "malay": "ms", "tagalog": "tl",
};
const LANGUAGE_CODES = new Set(Object.values(LANGUAGE_NAMES));
const hasOwn = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);

// Separators between several languages in one label (see decision.py _LANGUAGE_SPLIT).
const LANGUAGE_SPLIT = new RegExp(`[,;/&+|]|[${PY_SPACE}](?:and|or|e|ou|y|o)[${PY_SPACE}]`, "u");
const LANGUAGE_TAG = /^[a-z]{2}(?:[-_][a-z0-9]{1,8})*$/;

/** A label naming several languages is split; EVERY part must be recognised, else empty set. */
export function languageCodes(label: string): Set<string> {
  const codes = new Set<string>();
  for (const raw of pyLower(pyStrip(label)).split(LANGUAGE_SPLIT)) {
    const part = pyStrip(raw);
    if (!part) continue;
    const found = partCodes(part);
    if (!found.size) return new Set();
    for (const c of found) codes.add(c);
  }
  return codes;
}

function partCodes(part: string): Set<string> {
  const head = part.split(/[-_]/)[0];
  if (LANGUAGE_TAG.test(part) && LANGUAGE_CODES.has(head)) return new Set([head]);
  const out = new Set<string>();
  for (const m of part.matchAll(RE_LETTER_RUN)) if (hasOwn(LANGUAGE_NAMES, m[0])) out.add(LANGUAGE_NAMES[m[0]]);
  return out;
}

export interface Evaluation {
  decision: string;
  score: ScoreResult;
  pay: PayAssessment;
  gates: Record<string, string>;
  reasons: string[];
  serverOverrides: string[];
  total: Dec | null;
}

const cmpStr = cmpCodePoints; // Python sorts str by code point, not by UTF-16 unit

export function serverGateChecks(job: any, config: Config): [Record<string, string>, string[]] {
  const statuses: Record<string, string> = {};
  for (const g of GATES) statuses[g] = get(get(get(job, "gates"), g), "status");
  const overrides: string[] = [];
  const order: Record<string, number> = { pass: 0, unknown: 1, fail: 2 };
  const tighten = (gate: string, status: string, why: string) => {
    if (order[status] > order[statuses[gate]]) {
      statuses[gate] = status;
      overrides.push(`${gate} gate set to ${status}: ${why}`);
    }
  };
  const labels: string[] = get(job, "required_languages") ?? [];
  const codes = new Map<string, Set<string>>();
  for (const l of labels) codes.set(l, languageCodes(l));
  const found = new Set<string>();
  for (const c of codes.values()) for (const x of c) found.add(x);
  const disallowed = [...found].filter((x) => !config.allowedLanguages.has(x)).sort(cmpStr);
  const unclear = [...codes.entries()].filter(([, c]) => c.size === 0).map(([l]) => l).sort(cmpStr);
  if (disallowed.length && config.allowedLanguages.size) tighten("language", "fail", `requires ${disallowed.join(", ")}`);
  else if (unclear.length) tighten("language", "unknown", `unrecognised language label(s): ${unclear.join(", ")}`);

  const scope = get(job, "remote_scope");
  const isDict = scope !== null && typeof scope === "object" && !Array.isArray(scope);
  const hqRaw = get(job, "employer_hq_country");
  const hq = pyUpper(truthy(hqRaw) ? String(hqRaw) : "");
  const listed: unknown[] = isDict ? (get(scope, "countries") ?? []) : [];
  if (isDict && get(scope, "type") === "countries" && !listed.includes("BR")) {
    tighten("geography", "fail", "Brazil not in listed countries");
  } else if (get(job, "domestic_only") === true && hq && hq !== "BR") {
    tighten("geography", "fail", `employer hires only domestically in ${hq}`);
  } else if (!isDict || get(scope, "type") === "unknown") {
    tighten("geography", "unknown", "remote scope not stated in structured form");
  }
  return [statuses, overrides];
}

export function evaluate(job: any, config: Config): Evaluation {
  const score = computeScore(get(job, "scores"), config);
  const pay = assessPay(get(job, "salary"), config);
  const [gates, overrides] = serverGateChecks(job, config);
  const reasons = [...overrides];
  const done = (decision: string): Evaluation => ({
    decision, score, pay, gates, reasons, serverOverrides: overrides, total: score.total,
  });
  if (get(job, "availability") === "expired") {
    reasons.push("Listing expired");
    return done("archived");
  }
  const failed = GATES.filter((g) => gates[g] === "fail");
  if (failed.length) {
    reasons.push(`Failed gate(s): ${failed.join(", ")}`);
    return done("rejected");
  }
  if (!passesThreshold(score.total, config)) {
    reasons.push(`Score ${formatScore(score.total)} is not strictly above ${numText(config.threshold)}`);
    return done("rejected");
  }
  if (pay.status === BELOW) {
    reasons.push(pay.reason);
    return done("rejected");
  }
  const review: string[] = [];
  const unknown = GATES.filter((g) => gates[g] === "unknown");
  if (unknown.length) review.push(`Unresolved gate(s): ${unknown.join(", ")}`);
  if (get(job, "availability") !== "active") review.push("Listing availability not confirmed active");
  if (PAY_REVIEW.has(pay.status)) review.push(pay.reason);
  if (score.unknown.length) review.push(`Missing evidence scored as 0: ${score.unknown.join(", ")}`);
  if (score.unsupported.length) review.push(`Score without evidence reference: ${score.unsupported.join(", ")}`);
  if (review.length) {
    reasons.push(...review);
    return done("review");
  }
  reasons.push(`All gates pass, score ${formatScore(score.total)} > ${numText(config.threshold)}, ${pyLower(pay.reason)}`);
  return done("qualified");
}

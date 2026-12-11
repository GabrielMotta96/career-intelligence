// Batch validation: size, JSON, JSON Schema 2020-12 (v1.0/v1.1) and cross-field checks.
// Port of career_intel/validation.py. Formats mirror the Python checkers exactly
// (rfc3339-validator, jsonschema's date, rfc3986-validator), not Ajv's own formats.
import Ajv2020 from "ajv/dist/2020.js";
import schema from "../job_batch.schema.v1_1.json" with { type: "json" };
import { badText, JsonError, parse, UnsafeIntError } from "./pyjson.ts";
import { type Config, NA_ALLOWED } from "./rules.ts";
import { safeUrl } from "./keys.ts";
import { get, isStr, pyStrip, pyUpper } from "./pytext.ts";

export const MAX_BATCH_BYTES = 2_000_000;

export class BatchRejected extends Error {
  constructor(public errors: string[]) {
    super(errors.join("; "));
  }
}

export interface ValidationReport {
  batch: any;
  itemErrors: Map<number, string[]>;
}

// ------------------------------------------------------------------ formats
const RFC3339 =
  /^(\d{4})-(0[1-9]|1[0-2])-(\d{2})T(?:[01]\d|2[0123]):(?:[0-5]\d):(?:[0-5]\d)(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0123]):[0-5]\d)\n?$/;

function daysIn(year: number, month: number): number {
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  return [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
}

export function isDateTime(s: string): boolean {
  const m = RFC3339.exec(pyUpper(s));
  if (!m) return false;
  const y = +m[1], mo = +m[2], d = +m[3];
  return y !== 0 && d >= 1 && d <= daysIn(y, mo);
}

export function isDate(s: string): boolean {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (!m) return false;
  const y = +m[1], mo = +m[2], d = +m[3];
  return y >= 1 && mo >= 1 && mo <= 12 && d >= 1 && d <= daysIn(y, mo);
}

const HEX4 = "[0-9A-Fa-f]{1,4}";
const OCT = "(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)";
const LS32 = `(?:${HEX4}:${HEX4}|(?:${OCT}\\.){3}${OCT})`;
const IPV6 = [
  `(?:${HEX4}:){6}${LS32}`,
  `::(?:${HEX4}:){5}${LS32}`,
  `(?:${HEX4})?::(?:${HEX4}:){4}${LS32}`,
  `(?:(?:${HEX4}:)?${HEX4})?::(?:${HEX4}:){3}${LS32}`,
  `(?:(?:${HEX4}:){0,2}${HEX4})?::(?:${HEX4}:){2}${LS32}`,
  `(?:(?:${HEX4}:){0,3}${HEX4})?::(?:${HEX4}:)${LS32}`,
  `(?:(?:${HEX4}:){0,4}${HEX4})?::${LS32}`,
  `(?:(?:${HEX4}:){0,5}${HEX4})?::${HEX4}`,
  `(?:(?:${HEX4}:){0,6}${HEX4})?::`,
].join("|");
const AUTHORITY = `(?:(?:[a-zA-Z0-9_.~\\-!$&'()*+,;=:]|%[0-9A-Fa-f]{2})*@)?` +
  `(?:\\[(?:(?:${IPV6})|v[0-9A-Fa-f]+\\.[a-zA-Z0-9_.~\\-!$&'()*+,;=:]+)\\]` +
  `|(?:${OCT}\\.){3}${OCT}` +
  `|(?:[a-zA-Z0-9_.~\\-!$&'()*+,;=]|%[0-9A-Fa-f]{2})*)` +
  `(?::[0-9]*)?`;
const PCHAR = `(?:[a-zA-Z0-9_.~\\-!$&'()*+,;=:@]|%[0-9A-Fa-f]{2})`;
const QUERY = `(?:[a-zA-Z0-9_.~\\-!$&'()*+,;=:@/?]|%[0-9A-Fa-f]{2})*`;
const URI = new RegExp(
  `^[a-zA-Z][a-zA-Z0-9+.-]*:(?://${AUTHORITY}(?:/${PCHAR}*)*|/(?:${PCHAR}+(?:/${PCHAR}*)*)?|${PCHAR}+(?:/${PCHAR}*)*|)` +
    `(?:\\?${QUERY})?(?:#${QUERY})?\\n?$`,
);

export function isUri(s: string): boolean {
  return URI.test(s);
}

let validator: any = null;
function schemaValidator() {
  if (!validator) {
    const ajv = new (Ajv2020 as any)({ allErrors: true, strict: false, validateFormats: true });
    ajv.addFormat("date-time", { type: "string", validate: isDateTime });
    ajv.addFormat("date", { type: "string", validate: isDate });
    ajv.addFormat("uri", { type: "string", validate: isUri });
    validator = ajv.compile(schema);
  }
  return validator;
}

// ------------------------------------------------------------------ parse
export function utf8Length(s: string): number {
  return new TextEncoder().encode(s).length;
}

/** parse_batch: returns the batch object or throws BatchRejected. */
export function parseBatch(raw: string): any {
  if (utf8Length(raw) > MAX_BATCH_BYTES) throw new BatchRejected([`batch exceeds ${MAX_BATCH_BYTES} bytes`]);
  const text = raw.startsWith("﻿") ? raw.slice(1) : raw; // utf-8-sig
  let data: unknown;
  try {
    data = parse(text);
  } catch (e) {
    if (e instanceof UnsafeIntError) {
      throw new BatchRejected([e.message]);
    }
    if (e instanceof JsonError && e.message.startsWith("Nesting too deep")) {
      throw new BatchRejected(["invalid JSON: nested deeper than 512 levels"]);
    }
    if (e instanceof JsonError) throw new BatchRejected([`invalid JSON: ${e.message}`]);
    throw e;
  }
  if (data === null || typeof data !== "object" || Array.isArray(data)) {
    throw new BatchRejected(["batch must be a JSON object"]);
  }
  const bad = badText(data);
  if (bad) throw new BatchRejected([bad]);
  return data;
}

// ------------------------------------------------------------------ checks
function hasNonFinite(v: unknown): boolean {
  if (typeof v === "number") return !Number.isFinite(v);
  if (Array.isArray(v)) return v.some(hasNonFinite);
  if (v !== null && typeof v === "object") return Object.values(v).some(hasNonFinite);
  return false;
}

function filled(v: unknown): boolean {
  return isStr(v) && pyStrip(v) !== "";
}

/** Instant of an RFC 3339 timestamp in microseconds (fraction truncated like Python). */
export function instantMicros(value: string): bigint {
  const m = /^(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?([Zz]|([+-])(\d{2}):(\d{2}))$/.exec(value);
  if (!m) throw new RangeError(`Invalid isoformat string: ${JSON.stringify(value.slice(0, 40))}`);
  // Not Date.UTC: it reads years 0-99 as 1900-1999. setUTCFullYear takes the year as given.
  const d = new Date(0);
  d.setUTCFullYear(+m[1], +m[2] - 1, +m[3]);
  d.setUTCHours(+m[4], +m[5], +m[6], 0);
  const ms = d.getTime();
  let us = BigInt(ms) * 1000n + BigInt(((m[7] ?? "") + "000000").slice(0, 6));
  if (m[9]) {
    const off = (BigInt(+m[10]) * 60n + BigInt(+m[11])) * 60_000_000n;
    us = m[9] === "+" ? us - off : us + off;
  }
  return us;
}

function jobCrossChecks(job: any): string[] {
  const errors: string[] = [];
  for (const name of ["discovered_at", "evaluated_at"]) {
    if (String(job[name]).endsWith("\n")) errors.push(`${name}: not a valid RFC 3339 date-time`);
  }
  if (hasNonFinite(job)) errors.push("non-finite number present");
  const urls: unknown[] = [job.original_url, ...job.sources.map((s: any) => s.url)];
  for (const g of Object.values(job.gates) as any[]) if (get(g, "source_url")) urls.push(get(g, "source_url"));
  if (get(job.salary, "source_url")) urls.push(job.salary.source_url);
  for (const u of urls) {
    if (safeUrl(u) === null) errors.push("unsafe or malformed URL (only public http/https addresses are accepted)");
  }
  const sal = job.salary;
  if (sal.minimum !== null && sal.maximum !== null && sal.minimum > sal.maximum) {
    errors.push("salary minimum greater than maximum");
  }
  if (sal.monthly_usd_min !== null && sal.monthly_usd_max !== null && sal.monthly_usd_min > sal.monthly_usd_max) {
    errors.push("salary monthly_usd_min greater than monthly_usd_max");
  }
  if (sal.kind !== "unknown" && sal.minimum === null && sal.maximum === null) {
    errors.push(`salary kind '${sal.kind}' requires minimum or maximum`);
  }
  if (sal.kind === "unknown" && (sal.minimum !== null || sal.maximum !== null)) {
    errors.push("salary kind 'unknown' must not carry amounts");
  }
  if (job.decision === "qualified" && job.overall_score === null) errors.push("qualified decision requires overall_score");
  for (const [name, gate] of Object.entries(job.gates) as [string, any][]) {
    if ((gate.status === "pass" || gate.status === "fail") && !(filled(gate.evidence) || gate.source_url)) {
      errors.push(`gate '${name}' status '${gate.status}' requires evidence or source_url`);
    }
  }
  for (const [dim, item] of Object.entries(job.scores) as [string, any][]) {
    if (item.not_applicable) {
      if (!NA_ALLOWED.has(dim)) errors.push(`score '${dim}' cannot be not_applicable`);
      if (item.score !== null) errors.push(`score '${dim}' marked not_applicable must have null score`);
      if (!filled(item.explanation)) errors.push(`score '${dim}' not_applicable requires an explanation`);
    }
  }
  return errors;
}

export function validateBatch(batch: any, config: Config): ValidationReport {
  const itemErrors = new Map<number, string[]>();
  const batchErrors: string[] = [];
  const v = schemaValidator();
  if (!v(batch)) {
    for (const err of v.errors ?? []) {
      const path: string[] = err.instancePath.split("/").slice(1);
      const where = path.join("/") || "(root)";
      if (path.length >= 2 && path[0] === "jobs" && /^(0|[1-9][0-9]*)$/.test(path[1])) {
        const i = Number(path[1]);
        if (!itemErrors.has(i)) itemErrors.set(i, []);
        itemErrors.get(i)!.push(`${where}: ${err.message}`);
      } else {
        batchErrors.push(`${where}: ${err.message}`);
      }
    }
  }
  if (batchErrors.length) throw new BatchRejected(batchErrors);
  for (const name of ["started_at", "finished_at"]) {
    if (batch[name].endsWith("\n")) throw new BatchRejected([`${name}: not a valid RFC 3339 date-time`]);
  }
  const jobs = batch.jobs;
  if (jobs.length > config.maxJobsPerRun) {
    throw new BatchRejected([`batch has ${jobs.length} jobs; limit is ${config.maxJobsPerRun}`]);
  }
  if (batch.discovered_count < jobs.length) throw new BatchRejected(["discovered_count is smaller than the number of jobs"]);
  if (instantMicros(batch.finished_at) < instantMicros(batch.started_at)) {
    throw new BatchRejected(["finished_at is before started_at"]);
  }
  for (const check of batch.source_checks) {
    if (safeUrl(check.url) === null) throw new BatchRejected([`unsafe source_check URL`]);
  }
  jobs.forEach((job: any, i: number) => {
    if (itemErrors.has(i)) return;
    const problems = jobCrossChecks(job);
    if (problems.length) itemErrors.set(i, problems);
  });
  return { batch, itemErrors };
}

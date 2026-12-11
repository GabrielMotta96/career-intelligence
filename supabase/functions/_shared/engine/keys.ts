// Stable identifiers, duplicate keys, URL safety and ranking.
// Port of career_intel/dedup.py, sanitize.py and ranking.py.
import { type Dec, dec, Decimal } from "./rules.ts";
import {
  cmpCodePoints, get, pyLower, pyNormalize, pySplit, pyStrip, pyStripChars, RE_COMBINING, RE_HAS_SPACE, RE_NOT_WORD_SPACE_DOT,
  RE_SPACE_RUN, truthy, WORD_CLASS,
} from "./pytext.ts";
import { hostnameOf, parseQsl, portOf, PyValueError, urlencode, urlsplit, urlunsplit, userinfoOf } from "./pyurl.ts";

// ------------------------------------------------------------------ dedup
const TRACKING_PARAMS = new Set([
  "gh_src", "lever-source", "lever-origin", "trk", "trackingid", "refid", "fbclid", "gclid", "msclkid", "mc_cid", "mc_eid",
]);
const COMPANY_SUFFIXES = new Set([
  "inc", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh", "sa", "s.a", "bv", "plc", "ltda", "ag", "srl", "sl",
  "oy", "ab",
]);

export function fold(text: string): string {
  let t = pyNormalize(text, "NFKD").replace(RE_COMBINING, "");
  t = pyLower(t).replace(RE_NOT_WORD_SPACE_DOT, " ").replace(RE_SPACE_RUN, " ");
  return pyStrip(t);
}

export function normaliseCompany(name: string): string {
  const words = pySplit(fold(name)).map((w) => pyStripChars(w, "."));
  while (words.length && COMPANY_SUFFIXES.has(words[words.length - 1])) words.pop();
  return words.filter((w) => w).join(" ");
}

export function normaliseText(text: string | null | undefined): string {
  return fold(text || "").replaceAll(".", "");
}

/** May throw PyValueError (bad port, bad IPv6) exactly where Python raises ValueError. */
export function canonicalUrl(url: string): string {
  const parts = urlsplit(pyStrip(url));
  const scheme = pyLower(parts.scheme);
  let host = pyLower(hostnameOf(parts) || "");
  if (host.startsWith("www.")) host = host.slice(4);
  if (host.includes(":")) host = `[${host}]`;
  const port = portOf(parts);
  const netloc = port === null || port === 80 || port === 443 ? host : `${host}:${port}`;
  let path = (parts.path || "/").replace(/\/{2,}/g, "/");
  if (path.length > 1) path = path.replace(/\/+$/, "");
  const query = parseQsl(parts.query).filter(([k]) => {
    const lk = pyLower(k);
    return !lk.startsWith("utm_") && !TRACKING_PARAMS.has(lk);
  });
  query.sort((a, b) => cmpCodePoints(a[0], b[0]) || cmpCodePoints(a[1], b[1]));
  const fragment = parts.fragment.startsWith("/") || parts.fragment.startsWith("!") ? parts.fragment : "";
  return urlunsplit({ scheme, netloc, path, query: urlencode(query), fragment });
}

export function atsKey(job: any): string | null {
  const id = get(job, "ats_id");
  const atsId = pyStrip(truthy(id) ? String(id) : "");
  if (!atsId) return null;
  const prov = get(job, "ats_provider");
  const provider = pyLower(pyStrip(truthy(prov) ? String(prov) : "-"));
  const company = normaliseCompany(get(job, "company")) || fold(get(job, "company"));
  return `${provider}|${pyLower(atsId)}|${company}`;
}

export function fuzzyKey(job: any): string {
  return [normaliseCompany(get(job, "company")), normaliseText(get(job, "title")), normaliseText(get(job, "location"))]
    .join("|");
}

// ------------------------------------------------------------------ sanitize
const CONTROL = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩]/u;

export function safeUrl(url: unknown): string | null {
  if (typeof url !== "string" || [...url].length > 2048) return null;
  if (CONTROL.test(url) || RE_HAS_SPACE.test(url)) return null;
  let parts;
  try {
    parts = urlsplit(url);
  } catch (e) {
    if (e instanceof PyValueError) return null;
    throw e;
  }
  if (!["http", "https"].includes(pyLower(parts.scheme)) || !hostnameOf(parts)) return null;
  const [u, p] = userinfoOf(parts);
  if (truthy(u) || truthy(p)) return null;
  return url;
}

// ------------------------------------------------------------------ ranking
const SENIORITY_TIERS: Record<string, number> = {
  executive: 0, vp: 1, director: 2, head: 3, senior_manager: 4, manager: 5, lead: 6, senior_ic: 7, mid: 8, junior: 9,
  unknown: 10,
};
const B = `(?<![${WORD_CLASS}])`, E = `(?![${WORD_CLASS}])`, W = `[${WORD_CLASS}]`;
const bre = (p: string) => new RegExp(p.replaceAll("\\b<", B).replaceAll("\\b>", E).replaceAll("\\w", W), "u");
const SENIORITY_PATTERNS: [string, RegExp][] = [
  ["executive", bre("\\b<(?:chief \\w+ officer|cmo|c-level)\\b>")],
  ["vp", bre("\\b<(?:vp|svp|evp|vice president)\\b>")],
  ["director", bre("\\b<director\\b>")],
  ["head", bre("\\b<head of\\b>|\\b<head\\b>")],
  ["senior_manager", bre("\\b<senior manager\\b>|\\b<sr\\.? manager\\b>")],
  ["manager", bre("\\b<manager\\b>")],
  ["lead", bre("\\b<lead\\b>")],
  ["senior_ic", bre("\\b<(?:senior|sr\\.?)\\b>")],
  ["junior", bre("\\b<(?:junior|jr\\.?|intern|trainee)\\b>")],
];
const REGION_TIERS: Record<string, number> = { us: 0, eu: 0, uk: 0, latam: 1, other: 1, unknown: 2, brazil: 3 };
const PAY_CONFIDENCE: Record<string, number> = { high: 0, medium: 1, low: 2, unknown: 3 };
const own = (o: object, k: unknown) => typeof k === "string" && Object.prototype.hasOwnProperty.call(o, k);

export function seniorityLevel(job: any): string {
  const level = get(job, "seniority_level");
  if (truthy(level)) return level;
  const text = pyLower(`${get(job, "seniority") || ""} ${get(job, "title") || ""}`);
  for (const [name, re] of SENIORITY_PATTERNS) if (re.test(text)) return name;
  return "unknown";
}

export function regionTier(job: any): number {
  const r = get(job, "employer_region");
  if (truthy(get(job, "domestic_only")) && (r === undefined || r === null || r === "brazil" || r === "unknown")) {
    return REGION_TIERS.brazil;
  }
  const key = truthy(r) ? r : "unknown";
  return own(REGION_TIERS, key) ? REGION_TIERS[key] : 2;
}

type Key = (number | Dec)[];

function rankKey(row: any): Key {
  const s = get(row, "score");
  const score = s === undefined || s === null ? dec(-1) : dec(s);
  const sl = truthy(get(row, "seniority_level")) ? get(row, "seniority_level") : "unknown";
  const pc = truthy(get(row, "pay_confidence")) ? get(row, "pay_confidence") : "unknown";
  const date = get(row, "published_date") || get(row, "first_seen_at") || "";
  return [
    own(SENIORITY_TIERS, sl) ? SENIORITY_TIERS[sl] : SENIORITY_TIERS.unknown,
    regionTier(row),
    score.neg(),
    own(PAY_CONFIDENCE, pc) ? PAY_CONFIDENCE[pc] : 3,
    ...negDate(date),
  ];
}

function negDate(value: string): number[] {
  if (!value) return [1];
  return [0, ...[...String(value).slice(0, 10)].map((c) => -c.codePointAt(0)!)];
}

function cmpKey(a: Key, b: Key): number {
  const n = Math.min(a.length, b.length);
  for (let k = 0; k < n; k++) {
    const x = a[k], y = b[k];
    const c = x instanceof Decimal ? x.cmp(y as Dec) : x === y ? 0 : (x as number) < (y as number) ? -1 : 1;
    if (c) return c;
  }
  return a.length - b.length;
}

export function rank<T>(rows: T[]): T[] {
  return rows.map((r, i) => [rankKey(r), i, r] as const)
    .sort((x, y) => cmpKey(x[0], y[0]) || x[1] - y[1])
    .map((x) => x[2]);
}

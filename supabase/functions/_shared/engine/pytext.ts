// Python str semantics needed by the engine (strip, split, lower, \w, \s, \d), using the
// character classes exported from the Python reference (unicode_tables.ts).
import { PY_COMBINING, PY_DECIMAL, PY_SPACE, PY_UNASSIGNED, PY_WORD } from "./unicode_tables.ts";

export const RE_SPACE_RUN = new RegExp(`[${PY_SPACE}]+`, "gu");
const RE_LEADING_SPACE = new RegExp(`^[${PY_SPACE}]+`, "u");
const RE_TRAILING_SPACE = new RegExp(`[${PY_SPACE}]+$`, "u");
export const RE_HAS_SPACE = new RegExp(`[${PY_SPACE}]`, "u");
export const RE_COMBINING = new RegExp(`[${PY_COMBINING}]`, "gu");
/** Python [^\w\s.] */
export const RE_NOT_WORD_SPACE_DOT = new RegExp(`[^${PY_WORD}${PY_SPACE}.]`, "gu");
/** Python [^\W\d_]+ (letters and non-decimal numerics) */
export const RE_LETTER_RUN = new RegExp(`(?:(?![${PY_DECIMAL}_])[${PY_WORD}])+`, "gu");
export const WORD_CLASS = PY_WORD;

export function pyStrip(s: string): string {
  return s.replace(RE_LEADING_SPACE, "").replace(RE_TRAILING_SPACE, "");
}

export function pyStripChars(s: string, chars: string): string {
  let a = 0, b = s.length;
  while (a < b && chars.includes(s[a])) a++;
  while (b > a && chars.includes(s[b - 1])) b--;
  return s.slice(a, b);
}

/** Python str.split() with no arguments. */
export function pySplit(s: string): string[] {
  return pyStrip(s).split(RE_SPACE_RUN).filter((w) => w !== "");
}

// Python's Unicode version can be older than the JavaScript engine's. Characters Python does
// not know (category Cn there) stay unchanged in Python's lower()/upper()/normalize(), so they
// are kept out of the JavaScript mapping. They are case-less starters for Python, so mapping
// the text between them separately gives exactly Python's result.
const RE_UNASSIGNED_RUN = new RegExp(`[${PY_UNASSIGNED}]+`, "gu");
const RE_HAS_UNASSIGNED = new RegExp(`[${PY_UNASSIGNED}]`, "u");

function bySegments(s: string, f: (x: string) => string): string {
  if (!RE_HAS_UNASSIGNED.test(s)) return f(s);
  let out = "", last = 0;
  for (const m of s.matchAll(RE_UNASSIGNED_RUN)) {
    out += f(s.slice(last, m.index)) + m[0];
    last = m.index! + m[0].length;
  }
  return out + f(s.slice(last));
}

/** Python str.lower() */
export function pyLower(s: string): string {
  return bySegments(s, (x) => x.toLowerCase());
}

/** Python str.upper() */
export function pyUpper(s: string): string {
  return bySegments(s, (x) => x.toUpperCase());
}

/** Python unicodedata.normalize(form, s) */
export function pyNormalize(s: string, form: "NFC" | "NFD" | "NFKC" | "NFKD"): string {
  return bySegments(s, (x) => x.normalize(form));
}

/** Compare strings by Unicode code point (Python's str ordering). */
export function cmpCodePoints(a: string, b: string): number {
  const ia = a[Symbol.iterator](), ib = b[Symbol.iterator]();
  for (;;) {
    const x = ia.next(), y = ib.next();
    if (x.done || y.done) return x.done && y.done ? 0 : x.done ? -1 : 1;
    const cx = x.value.codePointAt(0)!, cy = y.value.codePointAt(0)!;
    if (cx !== cy) return cx < cy ? -1 : 1;
  }
}

/** Python bool(value) for JSON values. */
export function truthy(v: unknown): boolean {
  if (v === null || v === undefined || v === false || v === 0 || v === "") return false;
  if (Array.isArray(v)) return v.length > 0;
  if (typeof v === "object") return Object.keys(v as object).length > 0;
  return true;
}

export function isStr(v: unknown): v is string {
  return typeof v === "string";
}

/** Python dict.get(key) on a parsed JSON object (own properties only). */
export function get(obj: unknown, key: string): any {
  if (obj === null || typeof obj !== "object" || Array.isArray(obj)) return undefined;
  return Object.prototype.hasOwnProperty.call(obj, key) ? (obj as any)[key] : undefined;
}

/** null/undefined -> null (Python None). */
export function opt<T>(v: T | undefined | null): T | null {
  return v === undefined ? null : v;
}

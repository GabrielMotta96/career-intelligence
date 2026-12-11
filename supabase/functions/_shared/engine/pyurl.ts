// Port of the parts of Python 3.12 urllib.parse / ipaddress the reference engine uses
// (urlsplit, SplitResult.hostname/port/username/password, parse_qsl, urlencode with
// quote_plus, urlunsplit). WHATWG URL is NOT used: it normalises differently.
import { PY_SPACE } from "./unicode_tables.ts";
import { pyLower, pyNormalize } from "./pytext.ts";

export class PyValueError extends Error {}

const C0_OR_SPACE = new Set(Array.from({ length: 0x21 }, (_, k) => String.fromCharCode(k)));
const SCHEME_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+-.";
const USES_NETLOC = new Set([
  "", "ftp", "http", "gopher", "nntp", "telnet", "imap", "wais", "file", "mms", "https", "shttp", "snews",
  "prospero", "rtsp", "rtsps", "rtspu", "rsync", "svn", "svn+ssh", "sftp", "nfs", "git", "git+ssh", "ws", "wss",
  "itms-services",
]);

export interface SplitResult {
  scheme: string;
  netloc: string;
  path: string;
  query: string;
  fragment: string;
}

function partition(s: string, sep: string): [string, string, string] {
  const k = s.indexOf(sep);
  return k < 0 ? [s, "", ""] : [s.slice(0, k), sep, s.slice(k + sep.length)];
}

function rpartition(s: string, sep: string): [string, string, string] {
  const k = s.lastIndexOf(sep);
  return k < 0 ? ["", "", s] : [s.slice(0, k), sep, s.slice(k + sep.length)];
}

function isAsciiString(s: string): boolean {
  return /^[\x00-\x7f]*$/.test(s);
}

export function urlsplit(input: string): SplitResult {
  let url = input;
  let a = 0;
  while (a < url.length && C0_OR_SPACE.has(url[a])) a++;
  url = url.slice(a);
  url = url.replaceAll("\t", "").replaceAll("\r", "").replaceAll("\n", "");
  let scheme = "", netloc = "", query = "", fragment = "";
  const i = url.indexOf(":");
  if (i > 0 && /^[A-Za-z]/.test(url[0])) {
    let ok = true;
    for (const c of url.slice(0, i)) {
      if (!SCHEME_CHARS.includes(c)) {
        ok = false;
        break;
      }
    }
    if (ok) {
      scheme = pyLower(url.slice(0, i));
      url = url.slice(i + 1);
    }
  }
  if (url.slice(0, 2) === "//") {
    let delim = url.length;
    for (const c of "/?#") {
      const w = url.indexOf(c, 2);
      if (w >= 0) delim = Math.min(delim, w);
    }
    netloc = url.slice(2, delim);
    url = url.slice(delim);
    const hasOpen = netloc.includes("["), hasClose = netloc.includes("]");
    if ((hasOpen && !hasClose) || (hasClose && !hasOpen)) throw new PyValueError("Invalid IPv6 URL");
    if (hasOpen && hasClose) checkBracketedNetloc(netloc);
  }
  if (url.includes("#")) [url, , fragment] = partition(url, "#");
  if (url.includes("?")) [url, , query] = partition(url, "?");
  checkNetloc(netloc);
  return { scheme, netloc, path: url, query, fragment };
}

function checkNetloc(netloc: string) {
  if (!netloc || isAsciiString(netloc)) return;
  const n = netloc.replaceAll("@", "").replaceAll(":", "").replaceAll("#", "").replaceAll("?", "");
  const n2 = pyNormalize(n, "NFKC");
  if (n === n2) return;
  for (const c of "/?#@:") {
    if (n2.includes(c)) throw new PyValueError("netloc contains invalid characters under NFKC normalization");
  }
}

function checkBracketedNetloc(netloc: string) {
  const hostAndPort = rpartition(netloc, "@")[2];
  const [before, open, bracketed] = partition(hostAndPort, "[");
  let hostname: string;
  if (open) {
    if (before) throw new PyValueError("Invalid IPv6 URL");
    const [h, , port] = partition(bracketed, "]");
    hostname = h;
    if (port && !port.startsWith(":")) throw new PyValueError("Invalid IPv6 URL");
  } else {
    hostname = partition(hostAndPort, ":")[0];
  }
  checkBracketedHost(hostname);
}

function checkBracketedHost(hostname: string) {
  if (hostname.startsWith("v")) {
    if (!/^v[a-fA-F0-9]+\.[\s\S]+$/.test(hostname)) throw new PyValueError("IPvFuture address is invalid");
    return;
  }
  if (isIPv4(hostname)) throw new PyValueError("An IPv4 address cannot be in brackets");
  if (!isIPv6(hostname)) throw new PyValueError("does not appear to be an IPv4 or IPv6 address");
}

function parseOctet(o: string): number | null {
  if (!o || !/^[0-9]+$/.test(o) || o.length > 3) return null;
  if (o !== "0" && o[0] === "0") return null;
  const v = parseInt(o, 10);
  return v > 255 ? null : v;
}

export function isIPv4(s: string): boolean {
  if (!s) return false;
  const parts = s.split(".");
  return parts.length === 4 && parts.every((p) => parseOctet(p) !== null);
}

export function isIPv6(input: string): boolean {
  if (input.includes("/")) return false;
  const [addr, sep, scope] = partition(input, "%");
  if (sep && (!scope || scope.includes("%"))) return false;
  if (!addr) return false;
  const parts = addr.split(":");
  if (parts.length < 3) return false;
  if (parts[parts.length - 1].includes(".")) {
    if (!isIPv4(parts[parts.length - 1])) return false;
    parts.pop();
    parts.push("0", "0");
  }
  if (parts.length > 9) return false;
  let skip: number | null = null;
  for (let k = 1; k < parts.length - 1; k++) {
    if (!parts[k]) {
      if (skip !== null) return false;
      skip = k;
    }
  }
  let hi: number, lo: number;
  if (skip !== null) {
    hi = skip;
    lo = parts.length - skip - 1;
    if (!parts[0]) {
      hi -= 1;
      if (hi) return false;
    }
    if (!parts[parts.length - 1]) {
      lo -= 1;
      if (lo) return false;
    }
    if (8 - (hi + lo) < 1) return false;
  } else {
    if (parts.length !== 8 || !parts[0] || !parts[parts.length - 1]) return false;
    hi = parts.length;
    lo = 0;
  }
  const hext = (h: string) => /^[0-9a-fA-F]{1,4}$/.test(h);
  for (let k = 0; k < hi; k++) if (!hext(parts[k])) return false;
  for (let k = parts.length - lo; k < parts.length; k++) if (!hext(parts[k])) return false;
  return true;
}

function hostinfo(netloc: string): [string, string | null] {
  const hi = rpartition(netloc, "@")[2];
  const [, open, bracketed] = partition(hi, "[");
  let hostname: string, port: string;
  if (open) {
    let rest: string;
    [hostname, , rest] = partition(bracketed, "]");
    port = partition(rest, ":")[2];
  } else {
    [hostname, , port] = partition(hi, ":");
  }
  return [hostname, port ? port : null];
}

export function hostnameOf(r: SplitResult): string | null {
  const h = hostinfo(r.netloc)[0];
  if (!h) return null;
  const [name, pct, zone] = partition(h, "%");
  return pyLower(name) + pct + zone;
}

/** SplitResult.port: may throw PyValueError like Python. */
export function portOf(r: SplitResult): number | null {
  const p = hostinfo(r.netloc)[1];
  if (p === null) return null;
  if (!/^[0-9]+$/.test(p)) throw new PyValueError("Port could not be cast to integer value");
  const v = parseInt(p, 10);
  if (!(v >= 0 && v <= 65535)) throw new PyValueError("Port out of range 0-65535");
  return v;
}

export function userinfoOf(r: SplitResult): [string | null, string | null] {
  const [userinfo, have] = rpartition(r.netloc, "@");
  if (!have) return [null, null];
  const [u, hp, p] = partition(userinfo, ":");
  return [u, hp ? p : null];
}

// ------------------------------------------------------------------ percent coding
const HEX2 = /^[0-9a-fA-F]{2}/;
const DECODER = new TextDecoder("utf-8", { fatal: false, ignoreBOM: true });
const ENCODER = new TextEncoder();

function unquoteImpl(ascii: string): Uint8Array {
  const bits = ascii.split("%");
  const out: number[] = [];
  const push = (s: string) => {
    for (let k = 0; k < s.length; k++) out.push(s.charCodeAt(k));
  };
  push(bits[0]);
  for (let k = 1; k < bits.length; k++) {
    const item = bits[k];
    if (HEX2.test(item)) {
      out.push(parseInt(item.slice(0, 2), 16));
      push(item.slice(2));
    } else {
      out.push(0x25);
      push(item);
    }
  }
  return new Uint8Array(out);
}

export function unquote(s: string): string {
  if (!s.includes("%")) return s;
  let res = "";
  const re = /[\x00-\x7f]+/g;
  let prev = 0;
  for (const m of s.matchAll(re)) {
    res += s.slice(prev, m.index);
    res += DECODER.decode(unquoteImpl(m[0]));
    prev = m.index! + m[0].length;
  }
  return res + s.slice(prev);
}

export function unquotePlus(s: string): string {
  return unquote(s.replaceAll("+", " "));
}

const ALWAYS_SAFE = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-~";

function quote(s: string, safe: string): string {
  if (!s) return s;
  let out = "";
  for (const b of ENCODER.encode(s)) {
    const ch = String.fromCharCode(b);
    if (b < 128 && (ALWAYS_SAFE.includes(ch) || safe.includes(ch))) out += ch;
    else out += "%" + b.toString(16).toUpperCase().padStart(2, "0");
  }
  return out;
}

export function quotePlus(s: string, safe = ""): string {
  if (!s.includes(" ")) return quote(s, safe);
  return quote(s, safe + " ").replaceAll(" ", "+");
}

/** parse_qsl(qs, keep_blank_values=False) */
export function parseQsl(qs: string): [string, string][] {
  if (!qs) return [];
  const r: [string, string][] = [];
  for (const nv of qs.split("&")) {
    if (!nv) continue;
    const [name, , value] = partition(nv, "=");
    if (value) r.push([unquotePlus(name), unquotePlus(value)]);
  }
  return r;
}

export function urlencode(pairs: [string, string][]): string {
  return pairs.map(([k, v]) => quotePlus(k) + "=" + quotePlus(v)).join("&");
}

export function urlunsplit(p: SplitResult): string {
  let url = p.path;
  if (p.netloc) {
    if (url && url[0] !== "/") url = "/" + url;
    url = "//" + p.netloc + url;
  } else if (url.slice(0, 2) === "//") {
    url = "//" + url;
  } else if (p.scheme && USES_NETLOC.has(p.scheme) && (!url || url[0] === "/")) {
    url = "//" + url;
  }
  if (p.scheme) url = p.scheme + ":" + url;
  if (p.query) url = url + "?" + p.query;
  if (p.fragment) url = url + "#" + p.fragment;
  return url;
}

export const PY_SPACE_RE = new RegExp(`[${PY_SPACE}]`, "u");

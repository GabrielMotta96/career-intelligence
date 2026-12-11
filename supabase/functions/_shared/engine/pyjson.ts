// JSON exactly as the Python reference reads and fingerprints it.
//
// * parse():   Python json.loads semantics (duplicate keys: last wins; NaN/Infinity literals
//              refused; ints vs floats remembered), plus the reference's own checks (unsafe
//              integers, NUL characters, unpaired surrogates). "__proto__" is an ordinary key.
// * pyDumps(): byte-identical to json.dumps(value, sort_keys=True, ensure_ascii=False), so the
//              run fingerprint (SHA-256) matches the Python engine for the same batch.
//
// Every parsed number is a JS number; whether its lexeme was an integer is kept in INT_NODES
// (a WeakSet cannot hold numbers, so containers record which of their keys/indexes are ints).

export class JsonError extends Error {}

/** Containers -> keys (object) or indexes (array) whose value was written as a JSON integer. */
const INT_KEYS = new WeakMap<object, Set<string | number>>();

export const MAX_SAFE_INT = 9007199254740991n;

function markInt(container: object, key: string | number) {
  let s = INT_KEYS.get(container);
  if (!s) INT_KEYS.set(container, (s = new Set()));
  s.add(key);
}

export function isIntAt(container: object, key: string | number): boolean {
  return INT_KEYS.get(container)?.has(key) ?? false;
}

export interface ParseOptions {
  /** Refuse integers outside +/-(2^53-1) (the reference does, after parsing). */
  checkUnsafeInt?: boolean;
}

export function parse(text: string): unknown {
  let i = 0;
  const n = text.length;
  let unsafeInt = false;

  const ws = () => {
    while (i < n) {
      const c = text.charCodeAt(i);
      if (c === 0x20 || c === 0x09 || c === 0x0a || c === 0x0d) i++;
      else break;
    }
  };
  const fail = (msg: string): never => {
    throw new JsonError(`${msg} at char ${i}`);
  };

  const parseString = (): string => {
    // at opening quote
    i++;
    let out = "";
    let start = i;
    for (;;) {
      if (i >= n) fail("Unterminated string");
      const c = text.charCodeAt(i);
      if (c === 0x22) {
        out += text.slice(start, i);
        i++;
        return out;
      }
      if (c < 0x20) fail("Invalid control character");
      if (c === 0x5c) {
        out += text.slice(start, i);
        i++;
        if (i >= n) fail("Unterminated string");
        const e = text[i];
        i++;
        switch (e) {
          case '"': out += '"'; break;
          case "\\": out += "\\"; break;
          case "/": out += "/"; break;
          case "b": out += "\b"; break;
          case "f": out += "\f"; break;
          case "n": out += "\n"; break;
          case "r": out += "\r"; break;
          case "t": out += "\t"; break;
          case "u": {
            const hex = text.slice(i, i + 4);
            if (!/^[0-9a-fA-F]{4}$/.test(hex)) fail("Invalid \\uXXXX escape");
            out += String.fromCharCode(parseInt(hex, 16));
            i += 4;
            break;
          }
          default:
            fail("Invalid \\escape");
        }
        start = i;
      } else {
        i++;
      }
    }
  };

  const NUM = /-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?/y;

  type Val = { v: unknown; int: boolean };
  const parseValue = (depth: number): Val => {
    if (depth > 512) fail("Nesting too deep");
    ws();
    if (i >= n) fail("Expecting value");
    const c = text[i];
    if (c === "{") {
      i++;
      const obj: Record<string, unknown> = {};
      ws();
      if (text[i] === "}") {
        i++;
        return { v: obj, int: false };
      }
      for (;;) {
        ws();
        if (text[i] !== '"') fail("Expecting property name enclosed in double quotes");
        const key = parseString();
        ws();
        if (text[i] !== ":") fail("Expecting ':' delimiter");
        i++;
        const val = parseValue(depth + 1);
        Object.defineProperty(obj, key, { value: val.v, writable: true, enumerable: true, configurable: true });
        const ints = INT_KEYS.get(obj);
        if (val.int) markInt(obj, key);
        else ints?.delete(key);
        ws();
        if (text[i] === ",") {
          i++;
          continue;
        }
        if (text[i] === "}") {
          i++;
          return { v: obj, int: false };
        }
        fail("Expecting ',' delimiter");
      }
    }
    if (c === "[") {
      i++;
      const arr: unknown[] = [];
      ws();
      if (text[i] === "]") {
        i++;
        return { v: arr, int: false };
      }
      for (;;) {
        const val = parseValue(depth + 1);
        if (val.int) markInt(arr, arr.length);
        arr.push(val.v);
        ws();
        if (text[i] === ",") {
          i++;
          continue;
        }
        if (text[i] === "]") {
          i++;
          return { v: arr, int: false };
        }
        fail("Expecting ',' delimiter");
      }
    }
    if (c === '"') return { v: parseString(), int: false };
    if (text.startsWith("true", i)) {
      i += 4;
      return { v: true, int: false };
    }
    if (text.startsWith("false", i)) {
      i += 5;
      return { v: false, int: false };
    }
    if (text.startsWith("null", i)) {
      i += 4;
      return { v: null, int: false };
    }
    if (text.startsWith("NaN", i) || text.startsWith("Infinity", i) || text.startsWith("-Infinity", i)) {
      throw new JsonError("non-finite number constant is not allowed");
    }
    NUM.lastIndex = i;
    const m = NUM.exec(text);
    if (!m) fail("Expecting value");
    i = NUM.lastIndex;
    const lex = m![0];
    if (m![1] === undefined && m![2] === undefined) {
      const big = BigInt(lex);
      if (big > MAX_SAFE_INT || big < -MAX_SAFE_INT) unsafeInt = true;
      return { v: Number(big), int: true };
    }
    return { v: Number(lex), int: false };
  };

  const top = parseValue(0);
  ws();
  if (i !== n) fail("Extra data");
  if (unsafeInt) throw new UnsafeIntError();
  return top.v;
}

export class UnsafeIntError extends Error {
  constructor() {
    super("integer outside +/-9007199254740991 (not exact in every engine)");
  }
}

/** First problem with text the database cannot store (NUL, unpaired surrogate), or null. */
export function badText(value: unknown): string | null {
  const stack: unknown[] = [value];
  while (stack.length) {
    const v = stack.pop();
    if (typeof v === "string") {
      if (v.includes("\u0000")) return "text contains a NUL character (\\u0000), which cannot be stored";
      if (hasLoneSurrogate(v)) return "text contains an unpaired UTF-16 surrogate (invalid Unicode)";
    } else if (Array.isArray(v)) {
      for (let i = 0; i < v.length; i++) stack.push(v[i]); // not push(...v): that overflows the call stack on huge arrays
    } else if (v !== null && typeof v === "object") {
      for (const k of Object.keys(v)) {
        stack.push(k, (v as any)[k]);
      }
    }
  }
  return null;
}

export function hasLoneSurrogate(s: string): boolean {
  for (let k = 0; k < s.length; k++) {
    const c = s.charCodeAt(k);
    if (c >= 0xd800 && c <= 0xdbff) {
      const d = s.charCodeAt(k + 1);
      if (d >= 0xdc00 && d <= 0xdfff) {
        k++;
        continue;
      }
      return true;
    }
    if (c >= 0xdc00 && c <= 0xdfff) return true;
  }
  return false;
}

// ------------------------------------------------------------------ Python float repr
/** repr(float) of Python (shortest round-trip digits, Python's layout rules). */
export function pyFloatRepr(x: number): string {
  if (Number.isNaN(x)) return "NaN";
  if (x === Infinity) return "Infinity";
  if (x === -Infinity) return "-Infinity";
  if (x === 0) return Object.is(x, -0) ? "-0.0" : "0.0";
  const neg = x < 0;
  const s = String(Math.abs(x)); // shortest round-trip, closest
  let digits: string, decpt: number; // value = 0.DIGITS * 10^decpt
  const eIdx = s.indexOf("e");
  if (eIdx >= 0) {
    const mant = s.slice(0, eIdx), exp = parseInt(s.slice(eIdx + 1), 10);
    const [ip, fp = ""] = mant.split(".");
    digits = ip + fp;
    decpt = ip.length + exp;
  } else {
    const [ip, fp = ""] = s.split(".");
    if (ip === "0") {
      const z = fp.match(/^0*/)![0].length;
      digits = fp.slice(z);
      decpt = -z;
    } else {
      digits = ip + fp;
      decpt = ip.length;
    }
  }
  digits = digits.replace(/0+$/, "") || "0";
  let out: string;
  if (decpt <= -4 || decpt > 16) {
    const e = decpt - 1;
    const mant = digits.length > 1 ? `${digits[0]}.${digits.slice(1)}` : digits;
    out = `${mant}e${e < 0 ? "-" : "+"}${String(Math.abs(e)).padStart(2, "0")}`;
  } else if (decpt <= 0) {
    out = `0.${"0".repeat(-decpt)}${digits}`;
  } else if (decpt >= digits.length) {
    out = `${digits}${"0".repeat(decpt - digits.length)}.0`;
  } else {
    out = `${digits.slice(0, decpt)}.${digits.slice(decpt)}`;
  }
  return neg ? `-${out}` : out;
}

/** str() of a parsed JSON number as Python sees it (int lexeme -> int, else float repr). */
export function pyNumStr(container: object, key: string | number, x: number): string {
  if (isIntAt(container, key)) return BigInt(x).toString();
  return pyFloatRepr(x);
}

// ------------------------------------------------------------------ json.dumps
function dumpString(s: string): string {
  let out = '"';
  for (let k = 0; k < s.length; k++) {
    const ch = s[k];
    const c = s.charCodeAt(k);
    if (ch === '"') out += '\\"';
    else if (ch === "\\") out += "\\\\";
    else if (ch === "\n") out += "\\n";
    else if (ch === "\r") out += "\\r";
    else if (ch === "\t") out += "\\t";
    else if (ch === "\b") out += "\\b";
    else if (ch === "\f") out += "\\f";
    else if (c < 0x20) out += "\\u" + c.toString(16).padStart(4, "0");
    else out += ch;
  }
  return out + '"';
}

function cmpCP(a: string, b: string): number {
  // code point order (Python sort of str keys)
  const la = a.length, lb = b.length;
  let ia = 0, ib = 0;
  while (ia < la && ib < lb) {
    const ca = a.codePointAt(ia)!, cb = b.codePointAt(ib)!;
    if (ca !== cb) return ca < cb ? -1 : 1;
    ia += ca > 0xffff ? 2 : 1;
    ib += cb > 0xffff ? 2 : 1;
  }
  return (la - ia) - (lb - ib) === 0 ? 0 : ia >= la ? -1 : 1;
}

/** json.dumps(value, sort_keys=True, ensure_ascii=False) for a value produced by parse(). */
export function pyDumps(value: unknown, container?: object, key?: string | number): string {
  if (value === null) return "null";
  if (value === true) return "true";
  if (value === false) return "false";
  if (typeof value === "number") {
    if (container !== undefined && key !== undefined && isIntAt(container, key)) return BigInt(value).toString();
    return pyFloatRepr(value);
  }
  if (typeof value === "string") return dumpString(value);
  if (Array.isArray(value)) {
    if (value.length === 0) return "[]";
    return "[" + value.map((v, k) => pyDumps(v, value, k)).join(", ") + "]";
  }
  if (typeof value === "object") {
    const keys = Object.keys(value as object).sort(cmpCP);
    if (keys.length === 0) return "{}";
    return "{" + keys.map((k) => `${dumpString(k)}: ${pyDumps((value as any)[k], value as object, k)}`).join(", ") + "}";
  }
  throw new TypeError(`cannot serialise ${typeof value}`);
}

export async function sha256Hex(text: string): Promise<string> {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
}

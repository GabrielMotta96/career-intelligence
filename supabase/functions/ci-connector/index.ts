// Edge Function entry point (Supabase: supabase/functions/ci-connector). Fails closed: without
// every required secret it answers 503 and touches nothing.
//
// Secrets (supabase secrets set ...; never in code or Git):
//   CI_DB_SECRET_KEY            dedicated Supabase secret key for this connector (revocable alone)
//   CI_OWNER_USER_ID            the single owner whose data the connector may read and write
//   CONNECTOR_TOKEN_SHA256      SHA-256 (hex) of the bearer token configured in Claude
//   CONNECTOR_TOKEN_SHA256_NEXT optional second hash, only while rotating the token
//   CONNECTOR_ALLOWED_ORIGINS   optional, comma-separated; only if Claude's requests turn out to
//                               carry an Origin header (default: any request with Origin is refused)
// Secrets are read when an instance starts: after changing or removing one, REDEPLOY the
// function so that no warm instance keeps the old value (this is how a token is revoked).
// SUPABASE_URL is provided by the platform.
import { makeHandler, restDb } from "./app.ts";

function build(): ((req: Request) => Promise<Response>) | null {
  const url = Deno.env.get("SUPABASE_URL");
  const key = Deno.env.get("CI_DB_SECRET_KEY");
  const owner = Deno.env.get("CI_OWNER_USER_ID");
  const hashes = [Deno.env.get("CONNECTOR_TOKEN_SHA256"), Deno.env.get("CONNECTOR_TOKEN_SHA256_NEXT")]
    .filter((h): h is string => !!h).map((h) => h.trim().toLowerCase());
  if (!url || !key || !owner || !hashes.length) return null;
  try {
    return makeHandler({
      db: restDb(url, key),
      ownerId: owner,
      tokenHashes: hashes,
      allowedOrigins: (Deno.env.get("CONNECTOR_ALLOWED_ORIGINS") ?? "").split(",").map((o) => o.trim()).filter(Boolean),
      log: (event) => console.log(JSON.stringify(event)),
    });
  } catch {
    return null;
  }
}

const handler = build();
if (!handler) console.error(JSON.stringify({ error: "ci-connector is not configured; serving 503" }));

Deno.serve((req) =>
  handler ? handler(req) : new Response(JSON.stringify({ error: "not configured" }), {
    status: 503,
    headers: { "Content-Type": "application/json" },
  })
);

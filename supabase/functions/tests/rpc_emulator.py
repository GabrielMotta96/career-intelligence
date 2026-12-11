"""Local stand-in for Supabase's Data API RPC endpoint, for the connector integration tests.

Starts a throwaway PostgreSQL (pgserver), applies supabase/tests stub + every migration, creates
fictional test users, and serves POST /rest/v1/rpc/<fn> for the connector's functions, executed
as the service_role database role, exactly as PostgREST would. Errors return {"code": SQLSTATE}.
Fictional data only; nothing leaves the machine.

Requires: pip install pgserver psycopg  (not part of the app's requirements).
Usage: python rpc_emulator.py <project_dir> <port> <api_key> <owner_uuid> [<other_uuid>]
"""

# ruff: noqa: E501 - test tool
import json
import pathlib
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pgserver
import psycopg

ALLOWED = {"ci_get_config", "ci_state_snapshot", "ci_ingest_context", "ci_lookup_job", "ci_call_begin", "ci_log_call",
           "ingest_apply"}
proj, port, api_key, *owners = sys.argv[1], int(sys.argv[2]), sys.argv[3], *sys.argv[4:]
root = pathlib.Path(proj)
data = pathlib.Path(tempfile.mkdtemp(prefix="ci_rpc_emu_"))
srv = pgserver.get_server(data, cleanup_mode="stop")
uri = srv.get_uri()
with psycopg.connect(uri, autocommit=True) as c:
    c.execute((root / "supabase/functions/tests/supabase_stub.sql").read_text(encoding="utf-8"))
    for m in sorted((root / "supabase/migrations").glob("*.sql")):
        c.execute(m.read_text(encoding="utf-8"))
    for o in owners:
        c.execute("insert into auth.users (id, email) values (%s, %s)", (o, f"{o[:8]}@example.invalid"))
    SIGS = {}
    for name, args in c.execute(
            "select p.proname, coalesce(array_agg(format_type(t, null) order by o), '{}') from pg_proc p "
            "cross join lateral unnest(p.proargtypes) with ordinality as a(t, o) "
            "where p.pronamespace = 'public'::regnamespace and p.proname = any(%s) group by p.proname",
            (list(ALLOWED),)):
        SIGS[name] = args
    NAMES = dict(c.execute("select proname, proargnames from pg_proc where pronamespace = 'public'::regnamespace "
                           "and proname = any(%s)", (list(ALLOWED),)).fetchall())

local = threading.local()


def conn():
    if getattr(local, "c", None) is None:
        local.c = psycopg.connect(uri, autocommit=False)
    return local.c


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):  # noqa: N802
        if self.headers.get("apikey") != api_key:
            return self.reply(401, {"code": "PGRST301", "message": "bad key"})
        fn = self.path.rsplit("/", 1)[-1]
        if not self.path.startswith("/rest/v1/rpc/") or fn not in ALLOWED:
            return self.reply(404, {"code": "PGRST202"})
        args = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        names, types = NAMES[fn], SIGS[fn]
        if set(args) != set(names):
            return self.reply(404, {"code": "PGRST202"})
        sql = "select public.{}({}) as r".format(fn, ", ".join(f"{n} => %s::{t}" for n, t in zip(names, types, strict=True)))
        vals = [json.dumps(args[n]) if t == "jsonb" else args[n] for n, t in zip(names, types, strict=True)]
        c = conn()
        try:
            with c.transaction():
                c.execute("set local role service_role")
                row = c.execute(sql, vals).fetchone()
            return self.reply(200, row[0])
        except psycopg.Error as e:
            return self.reply(400, {"code": e.sqlstate or "XX000", "message": str(e).splitlines()[0][:200]})

    def do_PUT(self):  # noqa: N802  test helper: run admin SQL (seed approved config, counts)
        if self.headers.get("apikey") != api_key + "-admin":
            return self.reply(401, {})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        with psycopg.connect(uri, autocommit=True) as c:
            try:
                rows = c.execute(body["sql"], body.get("params") or []).fetchall()
            except psycopg.ProgrammingError:
                rows = []
        return self.reply(200, json.loads(json.dumps(rows, default=str)))


httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
print("READY", flush=True)
try:
    httpd.serve_forever()
finally:
    srv.cleanup()
    shutil.rmtree(data, ignore_errors=True)

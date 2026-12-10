"""Career Intelligence — dashboard.

Run:  .venv\\Scripts\\streamlit run dashboard\\app.py --server.address 127.0.0.1
Backend (CI_BACKEND in .env):
  local     (default) the local store (CI_STORE_PATH, default data/local_store.json)
  supabase  the Supabase project, after signing in. Uses ONLY the publishable key and the
            signed-in user's session, so Row Level Security applies to every read and write.
            The secret key is never read here; batches are imported by scripts/import_batch.py.
All job content is untrusted: it is shown as plain text, links are http(s)-only.
"""

from __future__ import annotations

import io
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel import supabase_client as sbc  # noqa: E402
from career_intel import views  # noqa: E402
from career_intel.config import load_config  # noqa: E402
from career_intel.ingest import ingest_batch  # noqa: E402
from career_intel.ranking import rank  # noqa: E402
from career_intel.repository import STAGES, Repository  # noqa: E402
from career_intel.sanitize import clean_text, md_escape, safe_url  # noqa: E402
from career_intel.scoring import format_score  # noqa: E402
from career_intel.supabase_store import SupabaseRepository  # noqa: E402
from career_intel.validation import MAX_BATCH_BYTES  # noqa: E402


def store_path() -> Path:
    return Path(os.environ.get("CI_STORE_PATH") or ROOT / "data" / "local_store.json")


DECISION_LABEL = {"qualified": "Qualified", "review": "Review", "rejected": "Not a fit",
                  "archived": "Archived (expired)"}
PAY_LABEL = {"meets": "Meets target", "credible_potential": "Range reaches target",
             "below": "Below target", "below_negotiable": "Below target (negotiable)",
             "low_confidence_estimate": "Low-confidence estimate",
             "estimate_below_target": "Estimate below target (unconfirmed)",
             "unsupported": "No pay evidence", "unknown": "Unknown"}

LOAD_ERRORS = (OSError, ValueError, KeyError, sbc.SupabaseError)


def backend() -> str:
    return (os.environ.get("CI_BACKEND") or "local").strip().lower()


def on_supabase() -> bool:
    return backend() == "supabase"


def sb_settings() -> sbc.Settings:
    return sbc.settings_from_env()  # publishable key only; never the secret key


def current_session() -> dict | None:
    """The signed-in user's session, refreshed shortly before it expires."""
    session = st.session_state.get("sb_session")
    if session and sbc.needs_refresh(session):
        try:
            session = sbc.refresh(sb_settings(), session)
            st.session_state["sb_session"] = session
        except sbc.AuthError:  # refresh refused: sign in again
            st.session_state.pop("sb_session", None)
            return None
        except sbc.SupabaseError:  # transient (network): keep the session, the page shows the error
            pass
    return session


def repo() -> Repository:
    if not on_supabase():
        return Repository(store_path())
    cached = st.session_state.get("_sb_repo")  # loaded once per page run (see main)
    if cached is None:
        session = current_session()
        if session is None:
            raise sbc.AuthError("not signed in")
        cached = SupabaseRepository(sbc.user_client(sb_settings(), session), session["user_id"])
        st.session_state["_sb_repo"] = cached
    return cached


def config():
    return load_config()


def age_days(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return (datetime.now(UTC) - dt).days


def money(v: str | None) -> str:
    return "—" if v is None else f"${float(v):,.0f}"


def frame(rows: list[dict]) -> pd.DataFrame:
    data = []
    for r in rows:
        data.append({
            "★": "★" if r["favorite"] else "",
            "Title": r["title"], "Company": r["company"], "Seniority": r["seniority_level"],
            "Region": r["employer_region"], "Fit": format_score(r["score"]),
            "Decision": DECISION_LABEL.get(r["decision"], r["decision"]),
            "Pay": PAY_LABEL.get(r["pay_status"], r["pay_status"]),
            "Pay kind": r["pay_kind"],
            "USD/month": f"{money(r['pay_monthly_usd_min'])}–{money(r['pay_monthly_usd_max'])}"
            if r["pay_monthly_usd_min"] or r["pay_monthly_usd_max"] else "—",
            "Stage": r["stage"], "Area": r["area"], "Location": r["location"],
            "Published": r["published_date"], "Sources": ", ".join(r["sources"]),
            "Link": r["url"],
        })
    return pd.DataFrame(data)


def show_table(rows: list[dict]) -> None:
    if not rows:
        st.info("No jobs match these filters.")
        return
    st.dataframe(
        frame(rows), hide_index=True, width="stretch",
        column_config={"Link": st.column_config.LinkColumn("Apply link", display_text="open")},
    )


def store_error(exc: Exception) -> None:
    if on_supabase():
        st.error(f"Could not load data from Supabase. {clean_text(str(exc), 300)}")
    else:
        st.error(f"Could not read the local store ({type(exc).__name__}). "
                 "Check data/local_store.json or re-seed the mock data.")


def empty_state() -> bool:
    """Show the empty or error state; True means the page should stop here."""
    try:
        has_jobs = bool(repo().jobs()) if on_supabase() else (
            store_path().exists() and bool(repo().jobs()))
    except LOAD_ERRORS as exc:
        store_error(exc)
        return True
    if not has_jobs and on_supabase():
        st.info("No data in Supabase yet. Batches are imported on this computer with "
                "`.venv\\Scripts\\python scripts\\import_batch.py` (see supabase/APPLY.md).")
        return True
    if not has_jobs:
        st.info(
            "No data yet. Load the fictional samples with "
            "`.venv\\Scripts\\python scripts\\seed_mock.py`, or import a batch on the "
            "**Import / Export** page."
        )
        return True
    return False


def safe_load_rows() -> tuple[Repository, list[dict]] | None:
    try:
        r = repo()
        return r, views.job_rows(r)
    except LOAD_ERRORS as exc:
        store_error(exc)
        return None


# ---------------------------------------------------------------- pages
def page_overview() -> None:
    st.title("Overview")
    if empty_state():
        return
    loaded = safe_load_rows()
    if not loaded:
        return
    r, rows = loaded
    o = views.overview(r, rows)
    c = st.columns(6)
    c[0].metric("Jobs tracked", o["discovered"])
    c[1].metric("Qualified", o["qualified"])
    c[2].metric("Review", o["review"])
    c[3].metric("Not a fit", o["rejected"])
    c[4].metric("Archived", o["archived"])
    c[5].metric("Average fit", format_score(o["avg_score"]))

    left, right = st.columns(2)
    with left:
        st.subheader("Compensation evidence")
        pay = pd.DataFrame([{"Kind": k or "unknown", "Jobs": v} for k, v in o["pay_kinds"].items()])
        st.dataframe(pay, hide_index=True, width="stretch")
        st.caption("Disclosed = stated by employer; estimated = sourced comparable; "
                   "unknown is never treated as zero.")
    with right:
        st.subheader("Latest run")
        run = o["last_run"]
        if run:
            st.write(f"**{md_escape(run['run_id'])}** — status `{run['status']}`")
            res = run["result"]
            st.write(f"Discovered (agent-reported): {run['discovered_count']} · "
                     f"accepted {res['accepted']} · new {res['new_jobs']} · "
                     f"duplicates {res['duplicates']} · rejected {res['rejected']} · "
                     f"quarantined {res['quarantined']}")
            for e in run.get("agent_errors", []):
                st.warning(md_escape(clean_text(e, 300)))  # agent text: no live Markdown links
        else:
            st.write("No runs recorded.")
        if o["quarantined"]:
            st.error(f"{o['quarantined']} item(s) in quarantine — the agent's score or decision "
                     "disagreed with the server. See Import / Export.")

    st.subheader("Top qualified (ranked: seniority → US/EU employer → fit → pay confidence → recency)")
    show_table(views.qualified_ranked(rows)[:5])


def page_jobs() -> None:
    st.title("Jobs")
    if empty_state():
        return
    loaded = safe_load_rows()
    if not loaded:
        return
    _, rows = loaded

    with st.expander("Filters", expanded=True):
        a, b, c, d = st.columns(4)
        decisions = a.multiselect("Decision", list(DECISION_LABEL), default=["qualified"],
                                  format_func=DECISION_LABEL.get)
        areas = b.multiselect("Area", sorted({r["area"] for r in rows}))
        sources = c.multiselect("Source", sorted({s for r in rows for s in r["sources"]}))
        regions = d.multiselect("Employer region", sorted({r["employer_region"] for r in rows}))
        e, f, g, h = st.columns(4)
        min_score = e.slider("Minimum fit", 0, 100, 0)
        pays = f.multiselect("Pay status", list(PAY_LABEL), format_func=PAY_LABEL.get)
        stages = g.multiselect("Stage", list(STAGES))
        max_age = h.number_input("Seen within (days, 0 = any)", 0, 365, 0)
        fav_only = st.checkbox("Favorites only")
        query = st.text_input("Search title/company")

    def keep(r: dict) -> bool:
        if decisions and r["decision"] not in decisions:
            return False
        if areas and r["area"] not in areas:
            return False
        if sources and not set(sources) & set(r["sources"]):
            return False
        if regions and r["employer_region"] not in regions:
            return False
        if min_score and (r["score"] is None or float(r["score"]) < min_score):
            return False
        if pays and r["pay_status"] not in pays:
            return False
        if stages and r["stage"] not in stages:
            return False
        if max_age:
            age = age_days(r["last_seen_at"])  # 0 (seen today) is a valid age, not "missing"
            if age is None or age > max_age:
                return False
        if fav_only and not r["favorite"]:
            return False
        if query and query.lower() not in f"{r['title']} {r['company']}".lower():
            return False
        return True

    selected = [r for r in rows if keep(r)]
    order = st.radio("Order", ["Ranked", "Fit (high→low)", "Newest"], horizontal=True)
    if order == "Ranked":
        selected = rank(selected)
    elif order == "Fit (high→low)":
        selected.sort(key=lambda r: float(r["score"] or -1), reverse=True)
    else:
        selected.sort(key=lambda r: r["published_date"] or r["first_seen_at"] or "", reverse=True)
    st.caption(f"{len(selected)} of {len(rows)} jobs · Fit is truncated, never rounded up; "
               "qualification requires strictly more than 90 (e.g. 90.0005 qualifies, 90.00 does not).")
    show_table(selected)


def page_detail() -> None:
    st.title("Job detail")
    if empty_state():
        return
    loaded = safe_load_rows()
    if not loaded:
        return
    r, rows = loaded
    options = {row["id"]: f"{row['title']} — {row['company']}" for row in rows}
    job_id = st.selectbox("Job", list(options), format_func=options.get)
    job = r.get_job(job_id)
    ev = r.latest_evaluation(job_id)
    app = r.get_application(job_id) or {}

    st.subheader(clean_text(job["title"], 300))
    st.text(f"{clean_text(job['company'], 200)} · {clean_text(job.get('location'), 200) or 'location n/a'}")
    link = safe_url(job.get("original_url"))
    if link:
        st.link_button("Open original posting", link)
    else:
        st.warning("Original URL failed safety checks and is not linked.")

    c = st.columns(4)
    c[0].metric("Fit (server)", format_score(ev["overall_score"]))
    c[1].metric("Evaluator decision", DECISION_LABEL.get(ev["decision"], ev["decision"]))
    c[2].metric("Pay", PAY_LABEL.get(ev["pay_status"], ev["pay_status"]))
    c[3].metric("Application stage", app.get("stage", "New"))

    fav = st.toggle("Favorite", value=bool(job.get("favorite")))
    if fav != bool(job.get("favorite")):
        try:
            r.set_favorite(job_id, fav)
            r.commit()
        except LOAD_ERRORS as exc:
            st.error(f"Favorite not saved. {clean_text(str(exc), 300)}")
        else:
            st.rerun()

    st.markdown("**Decision reasons (server)**")
    for reason in ev["reasons"]:
        st.text(f"• {clean_text(reason, 500)}")
    if job.get("possible_duplicate_of"):
        st.info("Possible duplicate of another listing with the same company/title/location. "
                "Not merged automatically.")

    st.markdown("**Eligibility gates**")
    st.dataframe(pd.DataFrame([
        {"Gate": g, "Server status": ev["gate_status"][g], "Agent status": v["status"],
         "Evidence": clean_text(v["evidence"], 500), "Source": safe_url(v["source_url"])}
        for g, v in ev["gates"].items()
    ]), hide_index=True, width="stretch",
        column_config={"Source": st.column_config.LinkColumn(display_text="source")})

    st.markdown("**Dimension scores**")
    cfg = config()
    st.dataframe(pd.DataFrame([
        {"Dimension": d, "Weight": float(cfg.weights[d]),
         "Score": "N/A" if v.get("not_applicable") else ("unknown (0)" if v["score"] is None
                                                          else v["score"]),
         "Explanation": clean_text(v["explanation"], 500),
         "Evidence": "; ".join(clean_text(e, 200) for e in v["evidence"])}
        for d, v in ev["scores"].items()
    ]), hide_index=True, width="stretch")

    if ev["gaps"]:
        st.markdown("**Gaps**")
        for gap in ev["gaps"]:
            st.text(f"• {clean_text(gap, 300)}")

    st.markdown("**Compensation**")
    sal = ev["salary"]
    st.text(
        f"Kind: {sal['kind']} · confidence: {sal['confidence']} · basis: {sal['compensation_basis']}\n"
        f"Original: {sal['currency'] or '—'} {sal['minimum'] or '—'}–{sal['maximum'] or '—'} "
        f"per {sal['period'] or '—'}"
        f"{' · ' + str(sal['weekly_hours']) + ' h/week' if sal['weekly_hours'] else ''}\n"
        f"Normalised USD/month: {money(ev['pay_monthly_usd_min'])}–{money(ev['pay_monthly_usd_max'])}\n"
        f"Evidence: {clean_text(sal['evidence'], 300) or '—'}"
    )
    if safe_url(sal.get("source_url")):
        st.link_button("Compensation source", sal["source_url"])

    st.markdown("**Sources**")
    st.dataframe(pd.DataFrame([
        {"Source": s["name"], "Type": s["type"], "Link": safe_url(s["url"]),
         "Discovered": s["discovered_at"]} for s in r.sources_for(job_id)
    ]), hide_index=True, width="stretch",
        column_config={"Link": st.column_config.LinkColumn(display_text="open")})

    st.markdown("**Agent rationale** (untrusted text, shown verbatim)")
    st.text(clean_text(ev["rationale"], 2000))
    with st.expander("Original description (untrusted, plain text)"):
        st.text(clean_text(job.get("description"), 20000) or "Not stored.")

    st.markdown("**Evaluation history** (append-only)")
    st.dataframe(pd.DataFrame([
        {"Evaluated": e["evaluated_at"], "Run": e["run_id"], "Fit": format_score(e["overall_score"]),
         "Decision": e["decision"], "Pay": e["pay_status"], "Rubric": e["rubric_version"],
         "Profile": e["profile_version"]} for e in r.evaluations_for(job_id)
    ]), hide_index=True, width="stretch")


def page_review() -> None:
    st.title("Review queue")
    st.caption("Unclear eligibility, unknown or low-confidence pay, missing evidence, or "
               "unconfirmed availability. These are never shown as qualified.")
    if empty_state():
        return
    loaded = safe_load_rows()
    if not loaded:
        return
    r, rows = loaded
    review = [x for x in rows if x["decision"] == "review"]
    if not review:
        st.success("Nothing to review.")
        return
    for row in review:
        ev = r.latest_evaluation(row["id"])
        with st.container(border=True):
            st.markdown(f"**{md_escape(row['title'])}** — {md_escape(row['company'])} · "
                        f"fit {format_score(row['score'])}")
            for reason in ev["reasons"]:
                st.text(f"• {clean_text(reason, 300)}")
            if row["url"]:
                st.link_button("Open posting", row["url"])


def page_applications() -> None:
    st.title("Application tracker")
    st.caption("Stage is yours. Once you change it here, rediscovery never overwrites it. "
               "'Rejected' here means the employer declined — not the evaluator's decision.")
    if empty_state():
        return
    loaded = safe_load_rows()
    if not loaded:
        return
    r, rows = loaded
    rows = [x for x in rows if x["decision"] in ("qualified", "review") or x["stage_set_manually"]]
    if not rows:
        st.info("No qualified or review jobs yet.")
        return
    df = pd.DataFrame([{
        "id": x["id"], "Title": x["title"], "Company": x["company"],
        "Evaluator decision": DECISION_LABEL.get(x["decision"]), "Stage": x["stage"],
        "Notes": (r.get_application(x["id"]) or {}).get("notes", ""),
        "Set by you": x["stage_set_manually"],
    } for x in rows])
    edited = st.data_editor(
        df, hide_index=True, width="stretch", key="apps",
        column_config={
            "id": None,
            "Stage": st.column_config.SelectboxColumn(options=list(STAGES), required=True),
            "Notes": st.column_config.TextColumn(max_chars=2000),
        },
        disabled=["Title", "Company", "Evaluator decision", "Set by you"],
    )
    if st.button("Save changes", type="primary"):
        changed = 0
        try:
            for before, after in zip(df.to_dict("records"), edited.to_dict("records"), strict=True):
                if before["Stage"] != after["Stage"] or before["Notes"] != after["Notes"]:
                    r.user_set_stage(after["id"], after["Stage"], notes=after["Notes"] or "")
                    changed += 1
            if changed:
                r.commit()
        except LOAD_ERRORS as exc:
            st.error(f"Saved {changed} change(s), then stopped: {clean_text(str(exc), 300)}")
            return
        if changed:
            st.success(f"Saved {changed} change(s).")
            st.rerun()
        else:
            st.info("No changes.")


def page_sources() -> None:
    st.title("Source intelligence")
    st.caption("A job found on several sources counts for each of them, so per-source totals "
               "can add up to more than the unique total.")
    if empty_state():
        return
    loaded = safe_load_rows()
    if not loaded:
        return
    r, rows = loaded
    st.metric("Unique qualified jobs", views.unique_qualified(rows))
    stats = views.source_stats(r, rows)
    st.dataframe(pd.DataFrame(stats), hide_index=True, width="stretch")


def page_import_export() -> None:
    st.title("Import / Export")
    try:
        r = repo()
    except LOAD_ERRORS as exc:
        store_error(exc)
        return
    if on_supabase():
        st.subheader("Import")
        st.info("With Supabase, batches are imported only from this computer with "
                "`.venv\\Scripts\\python scripts\\import_batch.py <file>`. The dashboard never "
                "holds the secret key needed to write job data.")
    else:
        import_section()
        r = repo()
    quarantine_and_export(r)


def import_section() -> None:
    st.subheader("Manual JSON import")
    st.caption("Upload a batch that follows automations/job_batch.schema(.v1_1).json. The server "
               "re-validates, recomputes scores and decisions, and quarantines conflicts. "
               "Re-importing the same run_id changes nothing.")
    up = st.file_uploader("Batch JSON", type=["json"])
    if up is not None and st.button("Ingest batch", type="primary"):
        raw = up.getvalue()
        if len(raw) > MAX_BATCH_BYTES:
            st.error("File too large.")
        else:
            r = repo()
            result = ingest_batch(raw, r, config())
            (st.success if result.status == "success" else st.warning)(
                f"Status: {result.status} · accepted {result.accepted} · new {result.new_jobs} · "
                f"duplicates {result.duplicates} · rejected {result.rejected} · "
                f"quarantined {result.quarantined}" + (" · (replayed, no changes)"
                                                      if result.replayed else ""))
            for err in result.errors:
                st.text(f"Item {err['index']}: " + " | ".join(clean_text(e, 300) for e in err["errors"]))


def quarantine_and_export(r: Repository) -> None:
    q = r.quarantine()
    st.subheader(f"Quarantine ({len(q)})")
    if q:
        st.dataframe(pd.DataFrame([
            {"Run": x["run_id"], "Title": clean_text(x["title"], 200),
             "Company": clean_text(x["company"], 200), "Server decision": x["server_decision"],
             "Server fit": format_score(x["server_score"]),
             "Reasons": " | ".join(clean_text(s, 200) for s in x["reasons"])} for x in q
        ]), hide_index=True, width="stretch")
    else:
        st.write("Empty.")

    st.subheader("Export")
    job_rows = views.job_rows(r) if r.jobs() else []
    if not job_rows:
        st.write("Nothing to export yet.")
        return
    rows = views.export_rows(job_rows, for_csv=False)
    csv = io.StringIO()
    pd.DataFrame(views.export_rows(job_rows, for_csv=True)).to_csv(csv, index=False)
    a, b = st.columns(2)
    a.download_button("Download CSV", csv.getvalue(), "career_intelligence_jobs.csv", "text/csv")
    b.download_button("Download JSON", json.dumps(rows, indent=1, ensure_ascii=False),
                      "career_intelligence_jobs.json", "application/json")
    st.caption("Exports contain job data only — no credentials or profile data.")


# ---------------------------------------------------------------- shell
PAGES = (
    (page_overview, "Overview", "overview"),
    (page_jobs, "Jobs", "jobs"),
    (page_detail, "Job detail", "detail"),
    (page_review, "Review queue", "review"),
    (page_applications, "Applications", "applications"),
    (page_sources, "Source intelligence", "sources"),
    (page_import_export, "Import / Export", "import-export"),
)


def page_login() -> None:
    st.title("Sign in")
    st.caption("Supabase development project. Your password goes only to Supabase Auth over "
               "HTTPS; it is not stored on this computer.")
    with st.form("login", clear_on_submit=True):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in", type="primary")
    if submitted:
        try:
            st.session_state["sb_session"] = sbc.sign_in(sb_settings(), email.strip(), password)
        except sbc.AuthError:
            st.error("Sign-in was not accepted. Check your email and password.")
        except sbc.SupabaseError as exc:
            st.error(clean_text(str(exc), 300))
        else:
            st.rerun()


def supabase_shell() -> bool:
    """Sign-in gate and sidebar for the Supabase backend. True = show the pages."""
    old = st.session_state.pop("_sb_repo", None)  # reload fresh data on every run
    if old is not None:
        old.client.close()
    try:
        settings = sb_settings()
    except sbc.SupabaseError as exc:
        st.error(f"{exc}. Fix .env and restart the dashboard.")
        return False
    session = current_session()
    if session is None:
        st.sidebar.info("SUPABASE (development project) — sign in to continue.")
        page_login()
        return False
    st.sidebar.warning("SUPABASE DEVELOPMENT PROJECT — private to your account (RLS).")
    if st.sidebar.button("Sign out"):
        sbc.sign_out(settings, session)
        st.session_state.pop("sb_session", None)
        st.rerun()
    return True


def main() -> None:
    st.set_page_config(page_title="Career Intelligence", layout="wide")
    # Allow-list: the dashboard process never loads the secret key into its environment.
    sbc.load_dotenv(ROOT / ".env", only=sbc.DASHBOARD_ENV)
    if on_supabase():
        if not supabase_shell():
            return
    else:
        st.sidebar.warning("LOCAL MOCK DATA — fictional employers. No external services connected.")
    nav = st.navigation([
        st.Page(fn, title=title, url_path=path, default=(i == 0))
        for i, (fn, title, path) in enumerate(PAGES)
    ])
    nav.run()


if __name__ == "__main__":  # Streamlit runs the script as __main__
    main()

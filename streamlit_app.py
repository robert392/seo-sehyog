"""🎓 UK Tuition SEO Control Panel — Streamlit app.
Run locally:  streamlit run streamlit_app.py
Deploy:       Streamlit Community Cloud → main file = streamlit_app.py, secrets in Settings → Secrets.
"""
import os, io, types, tempfile, contextlib, pathlib
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="UK Tuition SEO Control Panel", page_icon="🎓", layout="wide")

# Streamlit secrets → environment variables (the engine reads keys/config from env)
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, (str, int, float, bool)):
            os.environ.setdefault(_k, str(_v))
except Exception:
    pass

CORE_FILE = pathlib.Path(__file__).parent / "seo_core.py"
SECTION_FN = {"tech": "run_tech_health", "rank": "run_rankings", "ai": "run_ai_visibility", "qa": "run_qa_gate",
              "humanizer": "run_humanizer", "reviews": "run_reviews", "pr": "run_pr"}


# ───────────────────────── engine (one private copy per browser session) ─────────────────────────
def core():
    if "core" not in st.session_state:
        out_dir = tempfile.mkdtemp(prefix="seo_")
        os.environ["SEO_OUTPUT_DIR"] = out_dir
        mod = types.ModuleType("seo_core_session")
        mod.__file__ = str(CORE_FILE)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(CORE_FILE.read_text(encoding="utf-8"), str(CORE_FILE), "exec"), mod.__dict__)
        mod.CONFIG["OUTPUT_DIR"] = out_dir
        mod.CONFIG["SAVE_TO_DRIVE"] = False
        mod._applied_key = mod.CONFIG["GEMINI_API_KEY"]
        st.session_state.core = mod
        st.session_state.logs = {}
    return st.session_state.core


C = core()
S = st.session_state


def lines(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


def apply_settings():
    cfg = C.CONFIG
    cfg.update({
        "MODE": S.get("mode", cfg["MODE"]), "BRAND_NAME": S.get("brand", cfg["BRAND_NAME"]).strip(),
        "BRAND_ALIASES": [a.strip() for a in S.get("aliases", "").split(",") if a.strip()],
        "SITE_URL": S.get("site", cfg["SITE_URL"]).strip().rstrip("/"),
        "SITEMAP_URL": S.get("sitemap", cfg["SITEMAP_URL"]).strip(),
        "CONTACT_EMAIL": S.get("email", cfg["CONTACT_EMAIL"]).strip(),
        "SERVICE_AREA": S.get("area", cfg["SERVICE_AREA"]).strip(),
        "SPOKESPERSON": S.get("spokes", cfg["SPOKESPERSON"]).strip(),
        "FREE_RESOURCE_URL": S.get("freeres", cfg["FREE_RESOURCE_URL"]).strip(),
        "GEMINI_MODEL": S.get("gmodel", cfg["GEMINI_MODEL"]).strip(),
        "TARGET_KEYWORDS": lines(S.get("kw", "\n".join(cfg["TARGET_KEYWORDS"]))),
        "TRENDS_KEYWORDS": lines(S.get("tkw", "\n".join(cfg["TRENDS_KEYWORDS"])))[:5],
        "COMPETITORS": lines(S.get("comp", "\n".join(cfg["COMPETITORS"]))),
        "CRAWL_LIMIT": S.get("crawl", cfg["CRAWL_LIMIT"]),
        "GSC_PROPERTY": S.get("gscprop", cfg["GSC_PROPERTY"]).strip()})
    if S.get("ikey"):
        cfg["INDEXNOW_KEY"] = S["ikey"].strip()
    C.IS_LIVE = cfg["MODE"] == "live"
    key = (S.get("gkey") or os.environ.get("GEMINI_API_KEY", "")).strip()
    if key != C._applied_key:
        cfg["GEMINI_API_KEY"] = key
        C.GEMINI_CLIENT = None
        with contextlib.redirect_stdout(io.StringIO()):
            C.init_gemini()
        C._applied_key = key


def run(fn_name, label, **module_vars):
    """Apply settings, set module inputs, run a module with captured logs."""
    apply_settings()
    for k, v in module_vars.items():
        setattr(C, k, v)
    buf = io.StringIO()
    with st.spinner(f"Running {label}… (Gemini calls are spaced ~7s apart on the free tier)"):
        with contextlib.redirect_stdout(buf):
            res = C.safe_run(getattr(C, fn_name))
    S.logs[fn_name] = buf.getvalue()
    return res


def show_log(fn_name):
    if S.logs.get(fn_name):
        with st.expander("Run log"):
            st.code(S.logs[fn_name], language=None)


def src_badge(key):
    src = C.RESULTS.get(key, {}).get("source")
    if src:
        (st.success if src not in ("demo",) else st.info)(f"Data source: **{src}**" +
                                                           (" (sample data)" if src == "demo" else ""))


def save_upload(upload, name):
    if upload is None:
        return ""
    path = os.path.join(C.CONFIG["OUTPUT_DIR"], name)
    with open(path, "wb") as f:
        f.write(upload.getbuffer())
    return path


def df_or_info(df, msg="No data yet.", **kw):
    if df is None or (hasattr(df, "empty") and df.empty):
        st.caption(msg)
    else:
        if isinstance(df, pd.DataFrame):   # mixed-type text columns (e.g. "Breakout" vs 250) → strings
            df = df.astype({c: str for c in df.columns if df[c].dtype == object})
        st.dataframe(df, width="stretch", hide_index=True, **kw)


# ───────────────────────── SIDEBAR · SETUP ─────────────────────────
cfg = C.CONFIG
# Widget defaults (set once per session so edits are never overwritten)
for _k, _v in {"mode": cfg["MODE"], "brand": cfg["BRAND_NAME"], "aliases": ", ".join(cfg["BRAND_ALIASES"]),
               "site": cfg["SITE_URL"], "sitemap": cfg["SITEMAP_URL"], "email": cfg["CONTACT_EMAIL"],
               "area": cfg["SERVICE_AREA"], "spokes": cfg["SPOKESPERSON"], "freeres": cfg["FREE_RESOURCE_URL"],
               "gkey": "", "gmodel": cfg["GEMINI_MODEL"], "ikey": "", "kw": "\n".join(cfg["TARGET_KEYWORDS"]),
               "tkw": "\n".join(cfg["TRENDS_KEYWORDS"]), "comp": "\n".join(cfg["COMPETITORS"]),
               "crawl": cfg["CRAWL_LIMIT"], "gscprop": cfg["GSC_PROPERTY"]}.items():
    S.setdefault(_k, _v)
with st.sidebar:
    st.header("⚙️ Setup")
    st.caption("Fill this in once. Every Run button uses these settings.")
    st.radio("Mode", ["demo", "live"], key="mode", horizontal=True,
             format_func=lambda m: "Demo (sample data)" if m == "demo" else "Live (real site + APIs)")
    with st.expander("🏫 Business", expanded=True):
        st.text_input("Brand name", key="brand")
        st.text_input("Brand aliases (comma)", key="aliases")
        st.text_input("Website URL", key="site")
        st.text_input("Sitemap URL", key="sitemap")
        st.text_input("Contact email", key="email")
        st.text_input("Service area", key="area")
        st.text_input("PR spokesperson", key="spokes")
        st.text_input("Free resource URL", key="freeres")
    with st.expander("🔑 Keys"):
        has_secret = bool(os.environ.get("GEMINI_API_KEY"))
        st.text_input("Gemini API key", type="password", key="gkey",
                      help="Leave blank to use GEMINI_API_KEY from app Secrets.",
                      placeholder="Using key from Secrets ✓" if has_secret else "paste key (aistudio.google.com/apikey)")
        st.text_input("Gemini model", key="gmodel")
        st.text_input("IndexNow key", type="password", key="ikey",
                      placeholder="Using key from Secrets ✓" if cfg["INDEXNOW_KEY"] else "optional")
    with st.expander("🎯 Keywords & competitors"):
        st.text_area("Target keywords (1 per line)", key="kw", height=130)
        st.text_area("Trends keywords (max 5)", key="tkw", height=130)
        st.text_area("Competitors (1 per line)", key="comp", height=150)
        st.slider("Pages to crawl", 5, 300, step=5, key="crawl")
    with st.expander("📊 Search Console"):
        st.text_input("GSC property", key="gscprop")
        st.caption("API: add `GSC_SERVICE_ACCOUNT_JSON_CONTENT` in Secrets. Or upload CSV exports in the Rankings tab.")
    apply_settings()
    ok = lambda b: "🟢" if b else "⚪"
    st.markdown(f"**Status:** {'LIVE' if C.IS_LIVE else 'DEMO'} · {ok(C.GEMINI_CLIENT is not None)} Gemini · "
                f"{ok(cfg['INDEXNOW_KEY'])} IndexNow · {ok(os.path.exists(cfg['GSC_SERVICE_ACCOUNT_JSON']))} GSC API")
    if st.button("🔄 Reset session", width="stretch"):
        for k in list(S.keys()):
            del S[k]
        st.rerun()

st.title("🎓 UK Tuition SEO Control Panel")
st.caption("Set up in the sidebar → run any tab → 📊 Final Report. Nothing is published, posted or emailed automatically.")

tabs = st.tabs(["🩺 Technical", "📈 Rankings", "🤖 AI Visibility", "✅ QA Gate", "✍️ Humanizer",
                "⭐ Reviews", "📣 Digital PR", "📊 Final Report"])

# ───────────────────────── 1 · TECHNICAL ─────────────────────────
with tabs[0]:
    st.subheader("Technical health & instant indexing")
    st.caption("Crawls your sitemap: 404/500 errors, redirect chains, titles, descriptions, H1s, noindex and broken internal links.")
    c1, c2 = st.columns(2)
    link_limit = c1.number_input("Extra internal links to check", 0, 1000, cfg["LINK_CHECK_LIMIT"], 10)
    ping_after = c2.checkbox("Ping IndexNow with healthy URLs after the audit")
    if st.button("▶ Run technical audit", type="primary"):
        cfg["LINK_CHECK_LIMIT"] = int(link_limit)
        run("run_tech_health", "technical audit", PING_INDEXNOW_AFTER_AUDIT=ping_after)
    t = C.RESULTS.get("tech")
    if t:
        src_badge("tech")
        iss = t["issues_df"]
        sev = iss["severity"].value_counts() if not iss.empty else pd.Series(dtype=int)
        m = st.columns(4)
        m[0].metric("Pages crawled", len(t["pages_df"]))
        m[1].metric("🔴 High", int(sev.get("High", 0)))
        m[2].metric("🟠 Medium", int(sev.get("Medium", 0)))
        m[3].metric("🟡 Low", int(sev.get("Low", 0)))
        df_or_info(iss, "No issues found 🎉")
        with st.expander("All crawled pages"):
            df_or_info(t["pages_df"])
        st.caption(f"IndexNow: {t['indexnow'].get('status')} – {t['indexnow'].get('message')}")
    show_log("run_tech_health")
    st.divider()
    st.markdown("**⚡ Ping IndexNow now** (Bing, Yandex and others; Google doesn't use IndexNow)")
    urls = st.text_area("URLs (1 per line, must be on your site)", key="ping_urls")
    dry = st.checkbox("Dry run (don't send)", value=True)
    if st.button("Send IndexNow ping"):
        apply_settings()
        with contextlib.redirect_stdout(io.StringIO()):
            st.json(C.send_indexnow_ping(lines(urls), dry_run=dry))

# ───────────────────────── 2 · RANKINGS ─────────────────────────
with tabs[1]:
    st.subheader("Keyword rankings, geo & trending topics")
    st.caption("Search Console API → uploaded CSV → demo. Also Google Trends (UK) and Google News for topic ideas.")
    u1, u2 = st.columns(2)
    q_up = u1.file_uploader("GSC Queries.csv (optional)", type="csv")
    c_up = u2.file_uploader("GSC Countries.csv (optional)", type="csv")
    if st.button("▶ Run rankings & trends", type="primary"):
        cfg["GSC_QUERIES_CSV"] = save_upload(q_up, "gsc_queries_upload.csv")
        cfg["GSC_COUNTRIES_CSV"] = save_upload(c_up, "gsc_countries_upload.csv")
        if (q_up or c_up) and cfg["MODE"] != "live":
            st.warning("CSV uploads are only read in Live mode — switch Mode to Live in the sidebar.")
        run("run_rankings", "rankings & trends")
    r = C.RESULTS.get("rank")
    if r:
        st.info(f"Rankings: **{r['source']}** · Trends: **{r['trends_source']}** · Topic ideas: **{r['ideas_source']}**")
        st.markdown("**📌 Target keywords** (change: + means it moved up)")
        df_or_info(r["tracking"])
        a, b = st.columns(2)
        with a:
            st.markdown("**🌍 Countries (GSC)**")
            df_or_info(r["countries"])
        with b:
            st.markdown("**🗺️ UK nations (Google Trends)**")
            reg = r["regions"]
            if reg is not None and not reg.empty and "geoName" in reg:
                st.bar_chart(reg.set_index("geoName"))
            else:
                df_or_info(reg)
        st.markdown("**🔥 Rising queries**"); df_or_info(r["rising"])
        st.markdown("**🏙️ Top cities**"); df_or_info(r["cities"])
        st.markdown("**📰 News**"); df_or_info(r["news"], column_config={"link": st.column_config.LinkColumn()})
        st.markdown("**✍️ Blog topic ideas**"); df_or_info(r["ideas"])
    show_log("run_rankings")

# ───────────────────────── 3 · AI VISIBILITY ─────────────────────────
with tabs[2]:
    st.subheader("AI visibility & GEO monitoring")
    st.caption("Asks Gemini (with Google Search grounding) the questions parents ask, then scores brand mentions, ranking, citations and competitors.")
    aq = st.text_area("Parent questions (1 per line)", "\n".join(cfg["AI_VISIBILITY_QUERIES"]), height=140)
    c1, c2 = st.columns(2)
    alim = c1.slider("Questions to ask", 1, 15, C.AI_QUERY_LIMIT)
    asnip = c2.checkbox("Also use public DuckDuckGo snippets", value=C.USE_PUBLIC_SNIPPETS)
    with st.expander("📋 Add an answer from ChatGPT / Perplexity / AI Overviews"):
        eng = st.selectbox("Engine", ["ChatGPT", "Perplexity", "Google AI Overview", "Copilot", "Claude", "Other"])
        mq = st.text_input("Question asked", placeholder="best 11+ tuition in Kent")
        mr = st.text_area("Pasted answer (include links)", height=160)
        if st.button("➕ Add pasted answer"):
            if mr.strip():
                apply_settings()
                with contextlib.redirect_stdout(io.StringIO()):
                    res = C.add_manual_response(eng, mq, mr)
                st.success(f"Added: score {res['visibility_score']}/100 · {res['flags']}. "
                           f"{len(C.MANUAL_AI_RESPONSES)} pasted answer(s) will be included in the next run.")
            else:
                st.warning("Paste an answer first.")
    if st.button("▶ Run AI visibility check", type="primary"):
        cfg["AI_VISIBILITY_QUERIES"] = lines(aq)
        run("run_ai_visibility", "AI visibility check", AI_QUERY_LIMIT=alim, USE_PUBLIC_SNIPPETS=asnip)
    a = C.RESULTS.get("ai")
    if a:
        src_badge("ai")
        st.metric("AI visibility score", f"{a['score']}/100")
        df_or_info(a["summary"])
        x, y = st.columns([3, 2])
        with x:
            st.markdown("**🏁 Competitor mention matrix**"); df_or_info(a["matrix"])
        with y:
            st.markdown("**📊 Share of voice (% of answers)**"); st.bar_chart(a["share_of_voice"])
    show_log("run_ai_visibility")

# ───────────────────────── 4 · QA GATE ─────────────────────────
with tabs[3]:
    st.subheader("Pre-publish content & schema QA gate")
    st.caption("Leave all inputs empty to test the demo draft. Publishing stays BLOCKED until a human approves.")
    qurl = st.text_input("Draft URL", placeholder="https://staging.your-site.co.uk/blog/new-post")
    qh, qt = st.columns(2)
    qhtml = qh.text_area("…or paste HTML", height=180)
    qtext = qt.text_area("…or paste text / markdown", height=180)
    c1, c2 = st.columns(2)
    qkw = c1.text_input("Focus keyword", C.FOCUS_KEYWORD)
    qsch = c2.multiselect("Expected schema", list(C.SCHEMA_RULES), default=list(C.EXPECTED_SCHEMAS))
    c3, c4 = st.columns(2)
    qok = c3.checkbox("✅ I have reviewed this page (HUMAN APPROVAL)")
    qname = c4.text_input("Approver name")
    if st.button("▶ Run QA gate", type="primary"):
        run("run_qa_gate", "QA gate", DRAFT_URL=qurl, DRAFT_HTML=qhtml, DRAFT_TEXT=qtext, FOCUS_KEYWORD=qkw or "11+ tuition",
            EXPECTED_SCHEMAS=qsch, HUMAN_APPROVAL=qok, APPROVER_NAME=qname)
    q = C.RESULTS.get("qa")
    if q:
        gate = q["gate"]
        (st.success if gate.startswith("READY") else st.warning if gate.startswith("APPROVED") else st.error)(f"**{gate}**")
        st.dataframe(q["checklist"].style.map(
            lambda v: "background-color:#d1fae5" if v == "PASS" else "background-color:#fee2e2", subset=["status"]),
            width="stretch", hide_index=True)
        with st.expander(f"E-E-A-T detail ({q['eeat'].get('source')})"):
            st.json(q["eeat"])
    show_log("run_qa_gate")

# ───────────────────────── 5 · HUMANIZER ─────────────────────────
with tabs[4]:
    st.subheader("AI content humanizer")
    st.caption("Rewrites AI-sounding copy in a warm UK-parent tone: no ‘delve’ or ‘crucial’, varied sentence length, British spelling.")
    hin = st.text_area("AI draft", C.HUMANIZE_INPUT, height=200)
    if st.button("▶ Humanize", type="primary"):
        run("run_humanizer", "humanizer", HUMANIZE_INPUT=hin)
    h = C.RESULTS.get("humanizer")
    if h:
        st.caption(f"Method: {h['method']}")
        b1, b2 = st.columns(2)
        b1.markdown("**Before**"); b1.info(h["before"])
        b2.markdown("**After** (copy from the box)"); b2.text_area("After", h["after"], height=220, label_visibility="collapsed")
        st.dataframe(h["metrics"].astype(str), width="stretch")
    show_log("run_humanizer")

# ───────────────────────── 6 · REVIEWS ─────────────────────────
with tabs[5]:
    st.subheader("Local SEO & Google Business Profile reviews")
    st.caption("Tags sentiment and drafts privacy-safe replies for approval. You post the replies yourself in GBP.")
    rup = st.file_uploader("Reviews CSV (columns: reviewer, rating, review, date)", type="csv")
    rsheet = st.text_input("…or Google Sheet CSV link", placeholder="https://docs.google.com/spreadsheets/d/<ID>/export?format=csv")
    rraw = st.text_area("…or paste reviews (Name | Rating | Review, one per line)", C.RAW_REVIEWS_TEXT.strip(), height=150)
    if st.button("▶ Run review workflow", type="primary"):
        run("run_reviews", "review workflow", REVIEWS_CSV_PATH=save_upload(rup, "reviews_upload.csv"),
            REVIEWS_SHEET_CSV_URL=rsheet.strip(), RAW_REVIEWS_TEXT=rraw)
    rv = C.RESULTS.get("reviews")
    if rv and not rv["queue"].empty:
        st.info(f"Source: **{rv['source']}** · {rv['queue']['sentiment'].value_counts().to_dict()}")
        edited = st.data_editor(rv["queue"][["approved", "reviewer", "rating", "sentiment", "review", "draft_response"]],
                                width="stretch", hide_index=True, key="rev_editor",
                                column_config={"approved": st.column_config.CheckboxColumn("✅ Approve"),
                                               "draft_response": st.column_config.TextColumn("Draft reply (editable)", width="large")},
                                disabled=["reviewer", "rating", "sentiment", "review"])
        edited["status"] = edited["approved"].map({True: "APPROVED", False: "PENDING_APPROVAL"})
        st.download_button("⬇️ Download reply queue (CSV)", edited.to_csv(index=False), "gbp_review_replies.csv", "text/csv")
    show_log("run_reviews")

# ───────────────────────── 7 · DIGITAL PR ─────────────────────────
with tabs[6]:
    st.subheader("AI-assisted digital PR & outreach")
    st.caption("Finds UK parenting and education outlets via Google News RSS and drafts personalised pitches. Drafts only: you send them.")
    pq = st.text_area("Search topics (1 per line)", "\n".join(C.PR_SEARCH_QUERIES), height=150)
    pf = st.text_area("Extra RSS feeds (1 per line)", "\n".join(C.PR_RSS_FEEDS))
    plim = st.slider("Pitches to draft", 1, 15, C.PR_PITCH_LIMIT)
    if st.button("▶ Run PR prospecting", type="primary"):
        run("run_pr", "PR prospecting", PR_SEARCH_QUERIES=lines(pq), PR_RSS_FEEDS=lines(pf), PR_PITCH_LIMIT=plim)
    p = C.RESULTS.get("pr")
    if p:
        src_badge("pr")
        df_or_info(p["prospects"], column_config={"link": st.column_config.LinkColumn()})
        for _, row in p["pitches"].iterrows():
            with st.expander(f"✉️ {row['outlet']} — {row['subject']}"):
                st.text_area("Pitch", f"Subject: {row['subject']}\n\n{row['body']}", height=260,
                             key=f"pitch_{_}", label_visibility="collapsed")
                st.caption(f"Article: {row['article']} · {row['link']} · drafted by {row['drafted_by']}")
    show_log("run_pr")

# ───────────────────────── 8 · FINAL REPORT ─────────────────────────
with tabs[7]:
    st.subheader("📊 Final report")
    st.caption("Fill in the report details, choose the sections, then generate. You can view it here and download it.")
    rt = st.text_input("Report title", f"SEO & Growth Report – {cfg['BRAND_NAME']}")
    c1, c2 = st.columns(2)
    rby = c1.text_input("Prepared by")
    rerun = c2.checkbox("Re-run the selected modules first", value=True,
                        help="Untick to build the report only from the tabs you've already run.")
    rnotes = st.text_area("Notes for the reader", placeholder="e.g. Focus this month: GCSE Maths landing pages")
    secs = st.multiselect("Sections to include", list(C.REPORT_SECTIONS), default=list(C.REPORT_SECTIONS),
                          format_func=lambda k: C.REPORT_SECTIONS[k])
    if st.button("📊 GENERATE FINAL REPORT", type="primary", disabled=not secs):
        apply_settings()
        if rerun:
            C.RESULTS["errors"] = []
            prog = st.progress(0.0)
            for i, k in enumerate(secs, 1):
                prog.progress((i - 1) / len(secs), text=f"Running {C.REPORT_SECTIONS[k]}…")
                with contextlib.redirect_stdout(io.StringIO()):
                    C.safe_run(getattr(C, SECTION_FN[k]))
            prog.progress(1.0, text="Building report…")
        with contextlib.redirect_stdout(io.StringIO()):
            S.report_html = C.safe_run(C.generate_report, title=rt, prepared_by=rby, include=secs,
                                       notes=rnotes, download=False)
        if rerun:
            prog.empty()
    if S.get("report_html"):
        d1, d2 = st.columns(2)
        d1.download_button("⬇️ Download HTML report", S.report_html, os.path.basename(C.RESULTS.get("report_path", "seo_report.html")),
                           "text/html", width="stretch")
        with open(C.zip_outputs(), "rb") as f:
            d2.download_button("⬇️ Download all CSVs (zip)", f.read(), "seo_csv_exports.zip", "application/zip",
                               width="stretch")
        if C.RESULTS.get("errors"):
            st.warning(f"{len(C.RESULTS['errors'])} module error(s): " + "; ".join(e['module'] for e in C.RESULTS["errors"]))
        if hasattr(st, "iframe"):
            st.iframe(S.report_html, height=1800)   # report text is HTML-escaped by the engine
        else:
            components.html(S.report_html, height=1800, scrolling=True)

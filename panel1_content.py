"""PANEL 1 — Content Studio: Research → SEO Strategy → Draft → Humanize → Publish Pack (fully automatic)."""
import time

import pandas as pd
import streamlit as st

import sehyog_config as cfg
import sehyog_ai as ai
import sehyog_research as rs
import sehyog_seo as seo
import sehyog_pdf as pdf
import sehyog_theme as th

PANEL = {"id": "content", "phase": 1, "title": "Content Studio", "subtitle": "Research to publish-ready article"}
ORDER = ["research", "strategy", "draft", "humanize", "publish"]


class Run:
    """Holds the live UI slots and pushes animation/log updates."""
    def __init__(self, pipe_ph, log_ph, live_ph):
        self.pipe_ph, self.log_ph, self.live_ph = pipe_ph, log_ph, live_ph
        self.states = {k: "idle" for k in ORDER}
        self.lines, self.progress = [], 0

    def stage(self, key, state, progress=None):
        self.states[key] = state
        if progress is not None:
            self.progress = progress
        self.pipe_ph.markdown(th.pipeline(self.states, self.progress), unsafe_allow_html=True)

    def log(self, msg, running=True):
        self.lines.append((th.now(), msg))
        self.log_ph.markdown(th.activity(self.lines, running), unsafe_allow_html=True)

    def stream_into(self, gen, label):
        text, last = "", 0.0
        for chunk in gen:
            text += chunk
            if time.time() - last > 0.1:
                self.live_ph.markdown(th.writer(text, label), unsafe_allow_html=True)
                last = time.time()
        self.live_ph.markdown(th.writer(text, label + " · complete", done=True), unsafe_allow_html=True)
        return text


def _pick_refs(competitors, sources):
    """Real pages read during research; if none could be opened, the source domains Google returned."""
    if competitors:
        return [{"title": c["title"], "url": c["url"], "domain": c["domain"]} for c in competitors][:12]
    refs = []
    for s in sources:
        t = (s.get("title") or "").strip().lower()
        if t and "." in t and " " not in t and t not in {r["domain"] for r in refs}:
            refs.append({"title": t, "url": "https://" + t, "domain": t})
    return refs[:12]


def run_pipeline(inp, run):
    S = st.session_state
    key = None
    # 1 · RESEARCH ─────────────────────────────────────────────
    run.stage("research", "active", 4)
    run.log(f"Topic received: {inp['topic']}")
    run.log("Researching the live web (Google-grounded)…")
    try:
        research, sources = rs.grounded_research(inp["topic"], inp["audience"], log=run.log)
    except ai.LLMError as e:
        run.stage("research", "error"); run.log(str(e), running=False)
        st.error(f"Research stopped: {e}")
        return
    run.stage("research", "active", 14)
    run.log("Collecting live search demand (Google & DuckDuckGo autocomplete)…")
    keywords = rs.keyword_demand(inp["topic"], inp["focus_kw"], log=run.log)
    run.log("Reading top-ranking competitor pages…")
    competitors = rs.analyse_sources(sources, log=run.log)
    pages = rs.site_pages(competitors, log=run.log)
    run.stage("research", "done", 25)

    # 2 · STRATEGY ─────────────────────────────────────────────
    run.stage("strategy", "active")
    run.log("Building keyword strategy, outline and meta options…")
    try:
        strategy = rs.build_strategy(inp["topic"], inp["audience"], inp["ctype"], inp["words"], research,
                                     keywords, competitors, inp["focus_kw"])
    except ai.LLMError as e:
        run.stage("strategy", "error"); run.log(str(e), running=False)
        st.error(f"Strategy stopped: {e}")
        return
    pages = rs.relevant_pages(pages, inp["topic"] + " " + strategy["primary_keyword"] + " " +
                              " ".join(strategy["secondary_keywords"]))
    if len(pages) > 1:
        run.log(f"Selected {len(pages) - 1} relevant Sehyog page(s) for internal links")
    titles, descs = seo.rank_meta(strategy)
    best_t = titles[0]["text"] if titles else strategy.get("h1", inp["topic"])[:60]
    best_d = descs[0]["text"] if descs else ""
    run.log(f"Primary keyword: {strategy['primary_keyword']} · intent: {strategy.get('search_intent', 'n/a')}")
    if titles:
        run.log(f"Best meta title scored {titles[0]['score']}/100 of {len(titles)} options")
    if descs:
        run.log(f"Best meta description scored {descs[0]['score']}/100 of {len(descs)} options")
    run.stage("strategy", "done", 40)

    # 3 · DRAFT (live) ─────────────────────────────────────────
    run.stage("draft", "active")
    run.log(f"Writing a {inp['words']}-word {inp['ctype'].lower()} from the research…")
    try:
        draft = run.stream_into(ai.stream(seo.article_prompt(inp["topic"], inp["ctype"], inp["words"], inp["audience"],
                                                             strategy, research, pages, inp["notes"]),
                                          system=seo.article_system(), temperature=0.7), "Drafting article")
    except ai.LLMError as e:
        run.stage("draft", "error"); run.log(str(e), running=False)
        st.error(f"Drafting stopped: {e}")
        return
    run.log(f"Draft complete: {ai.text_metrics(draft)['Words']} words, {len(ai.cliche_hits(draft))} AI phrases detected")
    run.stage("draft", "done", 70)

    # 4 · HUMANIZE (live) ──────────────────────────────────────
    run.stage("humanize", "active")
    run.log("Draft handed to the Humanizer automatically…")
    try:
        final = run.stream_into(ai.stream(f"DRAFT:\n{draft}", system=ai.humanizer_system(inp["tone"]),
                                          temperature=0.85), "Humanizing")
        final, fixed = ai.cleanup_cliches(final, inp["tone"])
        if fixed:
            run.log(f"Polished {len(fixed)} remaining phrase(s): {', '.join(fixed)}")
    except ai.LLMError as e:
        run.log(f"Humanizer fallback used ({e})")
        final = ai.rule_based_humanize(draft)
    run.log(f"Humanized: AI phrases {len(ai.cliche_hits(draft))} → {len(ai.cliche_hits(final))}")
    # originality: compare against every page read in research; rewrite any copied sentence automatically
    orig = seo.originality(final, competitors)
    if orig["checked"]:
        run.log(f"Originality check against {orig['checked']} source pages: {orig['score']}/100")
        for attempt in range(2):
            if not orig["matches"]:
                break
            run.log(f"Rewriting {len(orig['matches'])} sentence(s) that matched a source…")
            final = seo.rewrite_matches(final, orig["matches"], inp["tone"])
            orig = seo.originality(final, competitors)
            run.log(f"Originality after rewrite: {orig['score']}/100")
    else:
        run.log("Originality check skipped: no source pages could be read this run")
    run.stage("humanize", "done", 90)

    # 5 · PUBLISH PACK ─────────────────────────────────────────
    run.stage("publish", "active")
    run.log("Running SEO quality gate and generating schema…")
    checks, score = seo.quality_gate(final, best_t, best_d, strategy["primary_keyword"],
                                     strategy["secondary_keywords"], pages, orig if orig["checked"] else None)
    h1 = next((l[2:].strip() for l in final.splitlines() if l.startswith("# ")), strategy.get("h1", inp["topic"]))
    meta = {"meta_title": best_t, "meta_description": best_d, "slug": strategy["slug"]}
    refs = _pick_refs(competitors, sources)
    r = {"inp": inp, "research": research, "keywords": keywords, "competitors": competitors, "pages": pages,
         "strategy": strategy, "titles": titles, "descs": descs, "draft": draft, "final": final, "meta": meta,
         "h1": h1, "checks": checks, "score": score, "refs": refs, "orig": orig,
         "m_before": ai.text_metrics(draft), "m_after": ai.text_metrics(final)}
    _rebuild(r)
    run.log(f"Quality score {score}/100 · PDF ready · schema ready", running=False)
    run.stage("publish", "done", 100)
    run.live_ph.empty()
    S.p1 = r


def _rebuild(r):
    r["schema"] = seo.schema_jsonld(r["h1"], r["meta"]["meta_description"], r["meta"]["slug"], r["final"])
    r["pdf"] = pdf.build_pdf(r["final"], r["meta"], include_meta=r["inp"]["seo_page"], references=r["refs"],
                             seo={**r["strategy"], "quality": f"{r['score']}/100"})
    r["file"] = pdf.pdf_filename(r["meta"])


# ───────────────────────── results ─────────────────────────
def _results_summary(r):
    m = r["m_after"]
    st.markdown(th.kpis([(f"{r['score']}/100", "SEO quality score", "ok" if r["score"] >= 80 else "warn"),
                         (m["Words"], "Words", ""), (m["AI cliches"], "AI phrases left", "ok" if not m["AI cliches"] else "warn"),
                         (f'{r["orig"]["score"]}/100' if r["orig"]["checked"] else "n/a", "Originality",
                          "ok" if r["orig"]["checked"] and not r["orig"]["matches"] else "warn")]), unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    c1.download_button("Download PDF", r["pdf"], r["file"], "application/pdf", type="primary", width="stretch")
    c2.download_button("Download Markdown", r["final"], r["file"].replace(".pdf", ".md"), "text/markdown", width="stretch")
    st.markdown(th.card(f'<div style="font-size:12px;color:#8C98B3;margin-bottom:4px">Meta title · {len(r["meta"]["meta_title"])} chars</div>'
                        f'<div style="font-weight:600;color:#8FB0FF;font-size:15px;margin-bottom:10px">{th.esc(r["meta"]["meta_title"])}</div>'
                        f'<div style="font-size:12px;color:#8C98B3;margin-bottom:4px">{th.esc(cfg.BLOG_BASE + r["meta"]["slug"])}</div>'
                        f'<div style="font-size:13.5px;color:#C9D2E6">{th.esc(r["meta"]["meta_description"])}</div>'
                        f'<div style="font-size:12px;color:#8C98B3;margin-top:6px">{len(r["meta"]["meta_description"])} chars</div>',
                        "Search preview"), unsafe_allow_html=True)


def _results_tabs(r):
    t1, t2, t3, t4, t5 = st.tabs(["Article", "SEO Pack", "Research", "Quality", "Draft vs Final"])
    with t1:
        st.markdown(r["final"])
        if r["refs"]:
            st.markdown("#### References")
            st.markdown(th.sources_list(r["refs"]), unsafe_allow_html=True)
    with t2:
        s = r["strategy"]
        a, b = st.columns(2)
        with a:
            st.markdown("**Meta title**")
            st.code(r["meta"]["meta_title"], language=None, wrap_lines=True)
            st.markdown("**Meta description**")
            st.code(r["meta"]["meta_description"], language=None, wrap_lines=True)
            st.markdown("**URL slug**")
            st.code(r["meta"]["slug"], language=None, wrap_lines=True)
        with b:
            st.markdown(f"**Primary keyword** · {th.esc(s.get('search_intent', ''))} intent", unsafe_allow_html=True)
            st.markdown(th.tags([s["primary_keyword"]] + s["secondary_keywords"], s["primary_keyword"]), unsafe_allow_html=True)
            st.markdown("**Related terms**")
            st.markdown(th.tags(s["lsi_terms"]), unsafe_allow_html=True)
            st.markdown(f"**Angle**  \n{s.get('angle', '')}")
        if len(r["titles"]) > 1 or len(r["descs"]) > 1:
            st.markdown("**Meta options, scored**")
            ti = st.selectbox("Meta title", range(len(r["titles"])), format_func=lambda i: f"{r['titles'][i]['score']}/100 · {r['titles'][i]['text']}",
                              index=next((i for i, t in enumerate(r["titles"]) if t["text"] == r["meta"]["meta_title"]), 0),
                              key="p1_title_pick") if r["titles"] else None
            di = st.selectbox("Meta description", range(len(r["descs"])), format_func=lambda i: f"{r['descs'][i]['score']}/100 · {r['descs'][i]['text']}",
                              index=next((i for i, d in enumerate(r["descs"]) if d["text"] == r["meta"]["meta_description"]), 0),
                              key="p1_desc_pick") if r["descs"] else None
            new_t = r["titles"][ti]["text"] if ti is not None else r["meta"]["meta_title"]
            new_d = r["descs"][di]["text"] if di is not None else r["meta"]["meta_description"]
            if (new_t, new_d) != (r["meta"]["meta_title"], r["meta"]["meta_description"]):
                r["meta"].update(meta_title=new_t, meta_description=new_d)
                r["checks"], r["score"] = seo.quality_gate(r["final"], new_t, new_d, s["primary_keyword"], s["secondary_keywords"], r["pages"],
                                                           r["orig"] if r["orig"]["checked"] else None)
                _rebuild(r)
                st.rerun()
        st.markdown("**Structured data (JSON-LD)** · Article + FAQPage + BreadcrumbList")
        st.code(f'<script type="application/ld+json">\n{r["schema"]}\n</script>', language="html", wrap_lines=True)
    with t3:
        a, b = st.columns([3, 2])
        with a:
            st.markdown(r["research"])
        with b:
            st.markdown("**Live search demand**")
            if r["keywords"]:
                st.dataframe(pd.DataFrame(r["keywords"])[["keyword", "signal"]].head(25), hide_index=True,
                             width="stretch", height=420)
            else:
                st.caption("Autocomplete sources were not reachable for this run.")
        if r["competitors"]:
            st.markdown("**Top-ranking pages analysed**")
            st.dataframe(pd.DataFrame([{"Domain": c["domain"], "Title": c["title"], "Words": c["words"],
                                        "H2/H3 covered": len(c["headings"]), "URL": c["url"]} for c in r["competitors"]]),
                         hide_index=True, width="stretch", column_config={"URL": st.column_config.LinkColumn()})
    with t4:
        a, b = st.columns([3, 2])
        with a:
            st.markdown(th.card(th.checklist(r["checks"]), f"SEO quality gate · {r['score']}/100"), unsafe_allow_html=True)
            o = r["orig"]
            if o["checked"]:
                body = (f'<div style="font-size:13.5px;color:#C9D2E6">{o["overlap"]}% of 8-word phrases matched '
                        f'{o["checked"]} researched pages. ' + ("No copied passages remain." if not o["matches"] else
                        f'{len(o["matches"])} sentence(s) still match:') + "</div>")
                body += "".join(f'<div style="font-size:12.5px;color:#E9A23B;margin-top:6px">“{th.esc(m["sentence"][:160])}” · {th.esc(m["source"])}</div>'
                                for m in o["matches"][:8])
                st.markdown(th.card(body, f"Originality · {o['score']}/100"), unsafe_allow_html=True)
            st.caption("Scores are computed from the text itself: SEO checks, readability, sentence variety, AI-phrase scan "
                       "and an exact-wording comparison with every source page read during research. They are not a "
                       "whole-web plagiarism scan or an AI-detector verdict; for a final whole-web check run the article "
                       "through a checker such as Copyscape before publishing.")
        with b:
            st.dataframe(pd.DataFrame([{"Metric": k, "Draft": r["m_before"][k], "Final": r["m_after"][k]} for k in r["m_before"]]),
                         hide_index=True, width="stretch")
    with t5:
        a, b = st.columns(2)
        a.markdown("**AI draft**")
        a.text_area("draft", r["draft"], height=460, label_visibility="collapsed", key="p1_draft_view")
        b.markdown("**Humanized final** (editable)")
        edited = b.text_area("final", r["final"], height=460, label_visibility="collapsed", key="p1_final_edit")
        if edited.strip() != r["final"].strip():
            if st.button("Apply edits and rebuild PDF", type="primary"):
                r["final"] = edited
                r["m_after"] = ai.text_metrics(edited)
                r["orig"] = seo.originality(edited, r["competitors"])
                r["checks"], r["score"] = seo.quality_gate(edited, r["meta"]["meta_title"], r["meta"]["meta_description"],
                                                           r["strategy"]["primary_keyword"], r["strategy"]["secondary_keywords"], r["pages"],
                                                           r["orig"] if r["orig"]["checked"] else None)
                _rebuild(r)
                st.rerun()


# ───────────────────────── page ─────────────────────────
def render(engine_ready):
    S = st.session_state
    pipe_ph = st.empty()
    done = {k: "done" for k in ORDER} if S.get("p1") else {}
    pipe_ph.markdown(th.pipeline(done, 100 if S.get("p1") else None), unsafe_allow_html=True)

    left, right = st.columns([4, 7], gap="large")
    with left:
        with st.form("p1_form", border=False):
            topic = st.text_input("Topic", key="p1_topic", placeholder="e.g. 11+ exam preparation timeline for Year 5")
            with st.expander("Options"):
                ctype = st.selectbox("Content type", cfg.CONTENT_TYPES)
                words = st.select_slider("Length (words)", [800, 1000, 1200, 1500, 1800, 2200], value=1500)
                tone = st.selectbox("Voice", cfg.TONES)
                focus_kw = st.text_input("Focus keyword (optional, otherwise chosen from research)", key="p1_focus")
                audience = st.text_input("Audience", cfg.AUDIENCE_DEFAULT)
                notes = st.text_area("Extra instructions (optional)", height=70)
                seo_page = st.checkbox("Add an SEO details page to the PDF", value=True)
            go = st.form_submit_button("Research & Generate", type="primary", width="stretch", disabled=not engine_ready)
        if not engine_ready:
            st.caption("The AI engine is not configured for this deployment.")
        log_ph = st.empty()
        if S.get("p1") and not go:
            log_ph.markdown(th.activity(S.get("p1_log", []), running=False), unsafe_allow_html=True)
    with right:
        live_ph = st.empty()
        if go:
            if not topic.strip():
                st.warning("Enter a topic to start.")
            else:
                S.pop("p1", None)
                run = Run(pipe_ph, log_ph, live_ph)
                run_pipeline({"topic": topic.strip(), "ctype": ctype, "words": words, "tone": tone,
                              "focus_kw": focus_kw.strip(), "audience": audience.strip() or cfg.AUDIENCE_DEFAULT,
                              "notes": notes.strip(), "seo_page": seo_page}, run)
                S.p1_log = run.lines
        if S.get("p1"):
            _results_summary(S.p1)
        elif not go:
            live_ph.markdown(th.empty_state("Ready when you are",
                                            "Enter a topic. The studio researches it live, builds the keyword strategy, "
                                            "writes the article, humanizes it and prepares the PDF, meta and schema automatically."),
                             unsafe_allow_html=True)
    if S.get("p1"):
        _results_tabs(S.p1)

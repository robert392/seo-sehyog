"""Sehyog AI Studio — single-site AI automation & SEO dashboard for www.sehyog.co.uk.

Panels are plug-ins: each panel module exposes PANEL and render(engine_ready).
Phase 1 (Content Studio) is live; Phases 2–5 are reserved slots that unlock in order.
Run locally:  streamlit run streamlit_app.py
"""
import streamlit as st

st.set_page_config(page_title="Sehyog AI Studio", page_icon="S", layout="wide", initial_sidebar_state="collapsed")

import sehyog_config as cfg   # noqa: E402
import sehyog_ai as ai        # noqa: E402
import sehyog_theme as th     # noqa: E402
import panel1_content         # noqa: E402

th.inject()

PANELS = [
    {**panel1_content.PANEL, "render": panel1_content.render},
    {"id": "audit", "phase": 2, "title": "Site Audit", "subtitle": "Weekly on-page, repository and technical health",
     "render": None, "coming": ["GitHub repository and sitemap crawl with a configurable URL limit",
                                "404/500 errors, redirect chains, titles, descriptions, H1/H2 structure",
                                "Broken internal links with the exact page and error",
                                "Schema and E-E-A-T quality gate with mandatory human approval"]},
    {"id": "indexing", "phase": 3, "title": "Indexing", "subtitle": "New page detection and instant indexing",
     "render": None, "coming": ["Repository and sitemap diff to detect new pages", "Indexed, pending and missed status",
                                "Automatic IndexNow submission and Google Indexing API hook"]},
    {"id": "growth", "phase": 4, "title": "Growth", "subtitle": "Rankings, reviews, social and AI visibility",
     "render": None, "coming": ["Keyword positions with week-on-week change", "UK trending topics and news",
                                "Google Business Profile review replies for approval", "Instagram and Facebook weekly metrics",
                                "AI visibility and digital PR outreach", "Reserved slot for the sub-module on hold"]},
    {"id": "report", "phase": 5, "title": "Weekly Report", "subtitle": "One trigger, one unified report",
     "render": None, "coming": ["Unified HTML report with status indicators and action items",
                                "Single run-all trigger and weekly GitHub Actions schedule",
                                "Automatic save to Google Drive with instant download"]},
]

S = st.session_state
S.setdefault("panel", PANELS[0]["id"])

engine_ready, engine_reason = ai.engine_status()

with st.sidebar:
    th.brand_block(cfg.BRAND, "AI Studio")
    st.markdown(f'<div class="sx-navlabel">Website</div>'
                f'<div style="font-size:13px;color:#C9D2E6;margin-left:6px">{th.esc(cfg.SITE_URL.replace("https://", ""))}</div>',
                unsafe_allow_html=True)

# Top navigation: always visible on every screen size
nav = st.columns(len(PANELS))
for col, p in zip(nav, PANELS):
    with col:
        st.markdown('<span class="sx-navmark"></span>', unsafe_allow_html=True)
        label = p["title"] if p["render"] else f"{p['title']} · P{p['phase']}"
        if st.button(label, key=f"nav_{p['id']}", width="stretch", type="primary" if S.panel == p["id"] else "secondary"):
            S.panel = p["id"]
            st.rerun()

current = next(p for p in PANELS if p["id"] == S.panel)
th.header(current["title"], current["subtitle"], [
    ("AI engine", "Online" if engine_ready else "Offline", "on" if engine_ready else "off"),
    ("Site", cfg.SITE_URL.replace("https://www.", ""), "on"),
    ("Market", "UK", "on"),
])
if not engine_ready and engine_reason:
    st.warning(engine_reason)
if current["render"]:
    current["render"](engine_ready)
else:
    th.locked_panel(current["phase"], current["title"], current["coming"])

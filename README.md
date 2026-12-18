# Sehyog AI Studio

Single-site AI automation and SEO dashboard for **www.sehyog.co.uk** (Streamlit + Gemini free tier).

| Panel | Status |
|---|---|
| Content Studio: live research → SEO strategy → draft → humanize → publish pack (PDF, meta, schema) | Phase 1 · live |
| Site Audit | Phase 2 |
| Indexing | Phase 3 |
| Growth | Phase 4 |
| Weekly Report | Phase 5 |

## Deploy (Streamlit Community Cloud)
Main file: `streamlit_app.py` · Python 3.12

Secrets (App → Settings → Secrets):
```toml
GEMINI_API_KEY = "your-free-key"
# Optional:
# GEMINI_MODEL = "gemini-2.5-flash"
# SEHYOG_PAGES = """11+ Tuition|https://www.sehyog.co.uk/11-plus-tuition
# GCSE Mock Test|https://www.sehyog.co.uk/gcse-mock-test"""
```

## Files
- `streamlit_app.py` – shell, navigation, panel registry
- `panel1_content.py` – Content Studio pipeline and UI
- `sehyog_research.py` – grounded web research, autocomplete demand, competitor pages, site routes, strategy
- `sehyog_seo.py` – meta scoring, article brief, quality gate, JSON-LD
- `sehyog_ai.py` – Gemini engine (rate limits, retries, streaming), humanizer, metrics
- `sehyog_pdf.py` – clean document PDF
- `sehyog_theme.py` – interface theme and animations
- `sehyog_config.py` – site settings

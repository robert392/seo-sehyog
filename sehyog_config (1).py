"""Sehyog Academy — single-site configuration (www.sehyog.co.uk).

Override any value in Streamlit Cloud → App → Settings → Secrets (or environment variables).
"""
import os
import datetime as _dt


def _secret(name: str, default: str = "") -> str:
    """Streamlit secrets → environment variable → default. Never raises."""
    try:
        import streamlit as st
        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except Exception:
        pass
    return str(os.environ.get(name, default)).strip()


BRAND = _secret("SEHYOG_BRAND", "Sehyog Academy")
SITE_URL = _secret("SEHYOG_SITE_URL", "https://www.sehyog.co.uk").rstrip("/")
SITEMAP_URL = _secret("SEHYOG_SITEMAP_URL", SITE_URL + "/sitemap.xml")
BLOG_BASE = _secret("SEHYOG_BLOG_BASE", SITE_URL + "/blog/")          # used for schema URLs
ABOUT = _secret("SEHYOG_ABOUT", (
    "Sehyog Academy is a UK tuition and exam-preparation provider offering expert tuition and mock exams "
    "for 11+, KS2, KS3, GCSE and A-Level, online and in person, with personalised learning and detailed "
    "performance analysis for every student."))
CONTACT = _secret("SEHYOG_CONTACT", "WhatsApp +44 7464 772331")
PDF_AUTHOR = _secret("PDF_AUTHOR", BRAND)

# Known site pages for internal linking (title|url per line). Auto-discovered pages are added at runtime.
KNOWN_PAGES = [l.split("|", 1) for l in _secret("SEHYOG_PAGES", "").splitlines() if "|" in l]
KNOWN_PAGES = [(t.strip(), u.strip()) for t, u in KNOWN_PAGES] or [("Sehyog Academy home", SITE_URL + "/")]

# Market
MARKET = "United Kingdom"
LANG = "en-GB"
AUDIENCE_DEFAULT = "UK parents and students preparing for 11+, KS2, KS3, GCSE and A-Level"

# AI engine (key comes only from Secrets — never shown in the interface)
GEMINI_API_KEY = _secret("GEMINI_API_KEY")


def gemini_key():
    """Read live every time, so a key added in Secrets works without restarting the app."""
    return _secret("GEMINI_API_KEY") or GEMINI_API_KEY
GEMINI_MODEL = _secret("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_MIN_INTERVAL = float(_secret("GEMINI_MIN_INTERVAL", "4"))

CONTENT_TYPES = ["Blog article", "Service / landing page", "Exam guide", "FAQ page"]
TONES = ["Warm and authoritative", "Friendly and conversational", "Professional and concise"]
YEAR = _dt.date.today().year

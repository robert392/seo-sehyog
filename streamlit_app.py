"""
Sehyog AI Studio — AI automation & SEO dashboard for www.sehyog.co.uk
Single-file build. Streamlit Community Cloud main file: streamlit_app.py

Secrets (App → Settings → Secrets):
    GEMINI_API_KEY = "your-key"

Panel 1 (Content Studio) is live: research → SEO strategy → draft → humanize → publish pack.
Panels 2–5 are reserved slots that unlock phase by phase.
"""
APP_VERSION = "3.2"

import streamlit as st
import warnings as _warnings

_warnings.filterwarnings("ignore", message=".*looks more like a URL.*")
st.set_page_config(page_title="Sehyog AI Studio", page_icon="S", layout="wide", initial_sidebar_state="collapsed")

from urllib.parse import urlparse, quote_plus
import concurrent.futures as cf
import datetime as _dt
import datetime as dt
import html as _h
import io
import json
import os
import re
import statistics
import time

from bs4 import BeautifulSoup
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, ListFlowable, ListItem,
                                HRFlowable, KeepTogether, PageBreak)
import pandas as pd
import requests


class _Section:
    """Lets each section keep its short prefix (cfg., ai., th., pdf., rs., seo.) inside one file."""
    def __getattr__(self, name):
        return globals()[name]


cfg = ai = th = pdf = rs = seo = _Section()



# ====================================================================================================
# CONFIGURATION
# ====================================================================================================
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


KEY_NAMES = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "gemini_api_key", "GEMINI_KEY", "api_key")


_KEY_IDX = [0]


def gemini_keys():
    """Main key plus optional backups GEMINI_API_KEY_2 … _5 (used when the first key's free limit is reached)."""
    keys = [_gemini_key_main()]
    for i in range(2, 6):
        k = str(_secret(f"GEMINI_API_KEY_{i}", "") or "").strip()
        if k:
            keys.append(k)
    return [k for k in dict.fromkeys(keys) if k]


def gemini_key():
    keys = gemini_keys()
    return keys[_KEY_IDX[0] % len(keys)] if keys else ""


def _gemini_key_main():
    """Read live every time (no restart needed). Accepts common names and [sections] in Secrets."""
    try:
        sec = st.secrets
        for n in KEY_NAMES:
            if n in sec and isinstance(sec[n], str) and sec[n].strip():
                return sec[n].strip()
        for k in sec:                                  # e.g. [gemini] api_key = "..."
            v = sec[k]
            if hasattr(v, "keys"):
                for n in KEY_NAMES:
                    if n in v and isinstance(v[n], str) and v[n].strip():
                        return v[n].strip()
    except Exception:
        pass
    for n in KEY_NAMES:
        if os.environ.get(n, "").strip():
            return os.environ[n].strip()
    return ""
GEMINI_MODEL = _secret("GEMINI_MODEL", "")          # empty = pick the best model this key can use
GEMINI_MIN_INTERVAL = float(_secret("GEMINI_MIN_INTERVAL", "1.5"))

CONTENT_TYPES = ["Blog article", "Service / landing page", "Exam guide", "FAQ page"]
TONES = ["Warm and authoritative", "Friendly and conversational", "Professional and concise"]
YEAR = _dt.date.today().year


# ====================================================================================================
# AI ENGINE (Gemini free tier)
# ====================================================================================================
_client = None
_types = None
_last_call = [0.0]


class LLMError(Exception):
    """Clean, user-facing engine error."""


def engine_status():
    """(ready, reason) for the header and a precise message when the engine is offline."""
    if not (cfg.gemini_key() or "").strip():
        return False, ("AI engine not connected: no GEMINI_API_KEY found in this app's Secrets. "
                       "Open this app's ⋮ → Settings → Secrets, add it, save, then reboot the app.")
    try:
        return get_client() is not None, ""
    except LLMError as e:
        return False, str(e)


def get_client(api_key=None):
    """google-genai client, or None when the engine isn't configured."""
    global _client, _types
    key = (api_key or cfg.gemini_key() or "").strip()
    if not key:
        return None
    if _client is not None and getattr(_client, "_sehyog_key", None) == key:
        return _client
    try:
        from google import genai
        from google.genai import types
        try:
            _client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=45_000))   # 45 s max per call
        except Exception:
            _client = genai.Client(api_key=key)
        _client._sehyog_key = key
        _types = types
        return _client
    except Exception as e:
        raise LLMError(f"AI engine could not start: {e}")


def _rotate_key():
    """Switch to the next backup key (if any) and give every model a fresh start."""
    if len(cfg.gemini_keys()) > 1:
        cfg._KEY_IDX[0] += 1
        _LAST_LIST.update(names=[], t=0.0)
        _bad_models.clear()
        try:
            st.session_state.pop("_sx_model", None)
            st.session_state.pop("_sx_model_lite", None)
        except Exception:
            pass


def _wait_turn():
    gap = cfg.GEMINI_MIN_INTERVAL - (time.time() - _last_call[0])
    if gap > 0:
        time.sleep(gap)


MODEL_PREFERENCE = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
                    "gemini-flash-latest", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest",
                    "gemini-2.5-flash", "gemini-2.5-flash-lite"]
_SKIP_MODEL = re.compile(r"image|tts|live|audio|embed|transcribe|omni|vision|thinking-exp|learnlm|gemma|aqa|robotics", re.I)
_bad_until = {}                # model -> time until which it is skipped (errors expire, nothing is banned forever)
_LAST_LIST = {"names": [], "error": "", "t": 0.0}


class _BadModels:
    """Temporarily skipped models. Busy/quota: 90 s; not found / no access: 30 min."""
    def add(self, model, ttl=90):
        _bad_until[model] = time.time() + ttl

    def clear(self):
        _bad_until.clear()

    def __contains__(self, model):
        t = _bad_until.get(model)
        if t and t < time.time():
            _bad_until.pop(model, None)
            return False
        return bool(t)


_bad_models = _BadModels()


def _is_quota(m):
    return "429" in m or "resource_exhausted" in m.lower() or "quota" in m.lower()


def _is_busy(m):
    """Google-side overload / temporary outage → switch model instead of waiting."""
    low = m.lower()
    return any(k in low for k in ("503", "unavailable", "overloaded", "high demand", "500 internal", "internal error",
                                  "deadline", "timed out", "timeout"))


def _is_model_error(m):
    low = m.lower()
    if "thinking" in low or "api key" in low or "api_key" in low:
        return False
    return ("not_found" in low or " 404" in low or "404 " in low or ("model" in low and ("not available" in low or
            "not supported" in low or "no longer" in low or "is not found" in low)))


def model_candidates(client):
    """Configured model first (if set), then every text Flash model this key can use, newest first."""
    names = []
    if _LAST_LIST["names"] and time.time() - _LAST_LIST["t"] < 1800:
        names = list(_LAST_LIST["names"])
    else:
        try:
            for m in client.models.list():
                n = (getattr(m, "name", "") or "").replace("models/", "")
                actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
                if n.startswith("gemini") and "flash" in n and not _SKIP_MODEL.search(n) and \
                        (not actions or "generateContent" in actions):
                    names.append(n)
            _LAST_LIST.update(names=names, error="", t=time.time())
        except Exception as e:
            _LAST_LIST.update(error=str(e)[:300], t=time.time())

    def rank(n):
        pref = MODEL_PREFERENCE.index(n) if n in MODEL_PREFERENCE else 99
        ver = re.findall(r"(\d+(?:\.\d+)?)", n)
        return (pref, "preview" in n, "lite" in n, -(float(ver[0]) if ver else 0.0))
    discovered = sorted(set(names), key=rank)
    ordered = ([cfg.GEMINI_MODEL] if cfg.GEMINI_MODEL else []) + discovered + \
        ([] if discovered else MODEL_PREFERENCE)
    ordered = [m for m in dict.fromkeys(ordered) if m]
    ok = [m for m in ordered if m not in _bad_models]
    if not ok:                                   # every model skipped: start fresh rather than fail
        _bad_models.clear()
        ok = ordered
    return ok


def _mkey(lite):
    return "_sx_model_lite" if lite else "_sx_model"


def active_model(client, lite=False):
    """Main Flash model for writing; the fastest 'lite' model for small structured tasks (plans, ideas, rewrites)."""
    try:
        cached = st.session_state.get(_mkey(lite))
    except Exception:
        cached = None
    if cached and cached not in _bad_models:
        return cached
    cands = model_candidates(client)
    if lite:
        cands = [c for c in cands if "lite" in c] + [c for c in cands if "lite" not in c]
    else:
        cands = [c for c in cands if "lite" not in c] + [c for c in cands if "lite" in c]
    return cands[0] if cands else "gemini-flash-latest"


def _remember_model(name, lite=False):
    try:
        st.session_state[_mkey(lite)] = name
    except Exception:
        pass


def _forget_model(lite=False):
    try:
        st.session_state.pop(_mkey(lite), None)
    except Exception:
        pass


def _friendly(e):
    m = str(e)
    if "API key not valid" in m or "API_KEY_INVALID" in m or "UNAUTHENTICATED" in m:
        return "The AI engine key was rejected by Google. Create a new key at aistudio.google.com/apikey and update Secrets."
    if _is_quota(m):
        return "Google's free daily/minute limit for this key is used up on every available model. Wait a few minutes, or add a second key as GEMINI_API_KEY_2 in Secrets."
    if _is_busy(m):
        return "Google's AI servers are busy right now. Please click Research & Generate again in a moment."
    if _is_model_error(m):
        return f"Google could not run the selected model ({m[:160]}). Please click again; the app switches model automatically."
    return f"AI engine error: {m[:220]}"


def _flag(name, value=None):
    """Per-session engine capability flags (e.g. search grounding or thinking control not available)."""
    try:
        if value is not None:
            st.session_state[name] = value
        return st.session_state.get(name, False)
    except Exception:
        return False


def _thinking_cfg():
    """Low thinking = much faster answers for writing tasks. Skipped automatically if the model rejects it."""
    if _flag("_sx_no_think"):
        return None
    try:
        fields = getattr(_types.ThinkingConfig, "model_fields", {}) or {}
        if "thinking_level" in fields:
            return _types.ThinkingConfig(thinking_level="low")
        return _types.ThinkingConfig(thinking_budget=0)
    except Exception:
        return None


def _config(system=None, temperature=0.7, grounded=False, json_mode=False, fast=True):
    kw = {"temperature": temperature}
    if system:
        kw["system_instruction"] = system
    if grounded:
        kw["tools"] = [_types.Tool(google_search=_types.GoogleSearch())]
    if json_mode:
        kw["response_mime_type"] = "application/json"
    if fast:
        tc = _thinking_cfg()
        if tc is not None:
            kw["thinking_config"] = tc
    return _types.GenerateContentConfig(**kw)


def _resp_text(resp):
    """resp.text, or the joined non-thought text parts if .text is empty."""
    try:
        t = (getattr(resp, "text", None) or "").strip()
        if t:
            return t
        parts = resp.candidates[0].content.parts or []
        return "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()
    except Exception:
        return ""


def _sources(resp):
    out, seen = [], set()
    try:
        gm = resp.candidates[0].grounding_metadata
        for ch in (getattr(gm, "grounding_chunks", None) or []):
            web = getattr(ch, "web", None)
            if web and web.uri and web.uri not in seen:
                seen.add(web.uri)
                out.append({"title": (web.title or "").strip(), "uri": web.uri})
    except Exception:
        pass
    return out


WAIT_NOTE = [None]          # UI sets this to show "continuing automatically in N s" instead of an error
PATIENCE = [8, 15, 25, 35]   # seconds to wait between full rounds when Google is busy / at its limit (~80 s max)


def ask(prompt, system=None, temperature=0.7, grounded=False, json_mode=False, retries=3, api_key=None, lite=False,
        patient=False):
    """patient=True (the article itself): never gives up on temporary Google problems: tries every model, then waits and tries again (about 80 s in total).
    Only a rejected / missing key stops immediately."""
    waits = [0] + PATIENCE if patient else [0]
    for rnd, wait in enumerate(waits):
        if wait:
            _bad_models.clear()
            _forget_model(lite)
            for left in range(wait, 0, -1):
                if WAIT_NOTE[0]:
                    try:
                        WAIT_NOTE[0](f"Google is busy · continuing automatically in {left}s (attempt {rnd + 1} of {len(PATIENCE) + 1})")
                    except Exception:
                        pass
                time.sleep(1)
        try:
            return _ask_once(prompt, system, temperature, grounded, json_mode, retries, api_key, lite)
        except LLMError as e:
            m = str(e)
            if "rejected" in m or "not configured" in m or "could not start" in m or rnd == len(waits) - 1:
                raise
    raise LLMError("AI engine error.")


def _ask_once(prompt, system=None, temperature=0.7, grounded=False, json_mode=False, retries=3, api_key=None, lite=False):
    """One call with retries, model fallback, grounding fallback and fast thinking. Returns (text, sources)."""
    client = get_client(api_key)
    if client is None:
        raise LLMError("AI engine is not configured.")
    if grounded and _flag("_sx_no_ground"):
        grounded = False
    last, attempt, switches = None, 0, 0
    while attempt < retries:
        client = get_client(api_key) or client
        model = active_model(client, lite)
        _wait_turn()
        try:
            resp = client.models.generate_content(model=model, contents=prompt,
                                                  config=_config(system, temperature, grounded, json_mode))
            _last_call[0] = time.time()
            _remember_model(model, lite)
            text = _resp_text(resp)
            if text:
                src = _sources(resp) if grounded else []
                if grounded and not src:
                    _flag("_sx_no_ground", True)          # grounding silently unavailable → skip it next time
                return text, src
            if grounded:                                  # empty answer with search on → retry without search
                _flag("_sx_no_ground", True)
                grounded = False
                continue
            last = LLMError("The AI engine returned an empty response.")
            attempt += 1
        except Exception as e:
            _last_call[0] = time.time()
            msg = str(e)
            low = msg.lower()
            if "thinking" in low and not _flag("_sx_no_think"):
                _flag("_sx_no_think", True)               # model doesn't accept thinking control → retry without
                continue
            if (_is_model_error(msg) or _is_busy(msg) or _is_quota(msg)) and switches < 8:
                # retired / overloaded / this model's free quota used → use the next model immediately
                _bad_models.add(model, 1800 if _is_model_error(msg) else 90)
                _forget_model(lite)
                switches += 1
                if _is_quota(msg) and switches >= 4:
                    _rotate_key()
                continue
            if grounded:
                _flag("_sx_no_ground", True)
                grounded = False
                continue
            last = LLMError(_friendly(e))
            if "rejected" in str(last) or _is_quota(msg) or _is_busy(msg):
                break                                     # the outer loop waits and tries every model again
            attempt += 1
            if _is_busy(msg):
                _bad_models.clear()                       # every model was busy: brief pause, then try again
            time.sleep(min(6, 2 * attempt))
    raise last or LLMError("AI engine error.")


def ask_json(prompt, system=None, temperature=0.5, api_key=None, lite=False):
    text, _ = ask(prompt, system, temperature, json_mode=True, api_key=api_key, lite=lite)
    data = parse_json(text)
    if data is None:
        raise LLMError("The AI engine returned an unreadable plan.")
    return data


def stream(prompt, system=None, temperature=0.7, api_key=None, lite=False):
    """Yield text chunks live. Falls back to a full call (with model fallback) if streaming fails before any text."""
    client = get_client(api_key)
    if client is None:
        raise LLMError("AI engine is not configured.")
    _wait_turn()
    got_any = False
    model = active_model(client, lite)
    try:
        for chunk in client.models.generate_content_stream(model=model, contents=prompt,
                                                           config=_config(system, temperature)):
            t = getattr(chunk, "text", None)
            if t:
                got_any = True
                yield t
        _last_call[0] = time.time()
        if got_any:
            _remember_model(model, lite)
            return
    except Exception as e:
        _last_call[0] = time.time()
        if got_any:
            raise LLMError(_friendly(e))
        if "thinking" in str(e).lower():
            _flag("_sx_no_think", True)
        if _is_model_error(str(e)) or _is_busy(str(e)) or _is_quota(str(e)):
            _bad_models.add(model, 1800 if _is_model_error(str(e)) else 90)
            _forget_model(lite)
    yield ask(prompt, system, temperature, api_key=api_key, lite=lite, patient=True)[0]


def parse_json(text):
    if not text:
        return None
    t = re.sub(r"```(?:json)?", "", text).strip()
    try:
        return json.loads(t)
    except Exception:
        m = re.search(r"\{.*\}", t, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None


# ───────────────────────── humanizer ─────────────────────────
AI_CLICHES = ["in today's fast-paced world", "in today's digital age", "in today's competitive world",
              "it is important to note", "it's important to note", "it is worth noting", "in conclusion",
              "navigating the complexities", "navigate the complexities", "unlock your potential",
              "unlock their full potential", "game-changer", "game changer", "delve", "delving", "crucial",
              "furthermore", "moreover", "holistic", "paramount", "leverage", "leveraging", "embark",
              "embarking", "tapestry", "realm", "landscape", "elevate", "empower", "foster", "pivotal",
              "seamless", "robust", "ever-evolving", "testament", "dive into", "look no further",
              "cutting-edge", "plethora", "myriad", "harness", "unleash", "vital", "comprehensive guide",
              "in the realm of", "whether you're", "when it comes to", "a world of"]

TONE_NOTES = {
    "Warm and authoritative": "warm, reassuring and expert, like an experienced tutor speaking to a parent",
    "Friendly and conversational": "friendly and natural, like a helpful teacher at a parents' evening",
    "Professional and concise": "clear, confident and concise, like a respected school's official voice",
}


def humanizer_system(tone):
    return f"""You are a senior UK copy editor for {cfg.BRAND}. Rewrite the draft so it reads as if an experienced person wrote it.
Voice: {TONE_NOTES.get(tone, TONE_NOTES['Warm and authoritative'])}.
Rules:
- Keep the exact Markdown structure: H1, H2/H3 headings (light rewording allowed), lists, FAQ questions and every Markdown link.
- Keep every fact, figure, keyword and claim. Never add statistics, results, prices or credentials.
- Mix short sentences with longer ones. Use contractions and plain words. British English spelling.
- Never use: {', '.join(AI_CLICHES)}.
- No em dashes, no emojis, no rhetorical openers like "Let's" or "Have you ever wondered".
Return ONLY the rewritten Markdown."""


_RULES = [
    (r"in today'?s (fast-paced|digital|competitive) (world|age),?\s*", ""),
    (r"it(?: is|'s) (important|worth) (to note|noting) that\s*", ""), (r"\bin conclusion,?\s*", ""),
    (r"\bfurthermore,?\s*", "Also, "), (r"\bmoreover,?\s*", "On top of that, "),
    (r"\b(help )?unlock(ing)? (your|their) (full )?potential\b", "help them do their best"),
    (r"\blet'?s delve into\b", "Here's"), (r"\bdelve into\b", "look at"), (r"\bdelving into\b", "looking at"),
    (r"\bdive into\b", "look at"), (r"\bcrucial\b", "important"), (r"\bparamount\b", "essential"),
    (r"\ba holistic\b", "an all-round"), (r"\bholistic\b", "all-round"), (r"\bleverag(e|ing)\b", "us\\1"),
    (r"\bgame[- ]changer\b", "big help"), (r"\bnavigat(e|ing) the complexities of\b", "work through"),
    (r"\bembark(ing)? on\b", "start\\1"), (r"\bempower\b", "help"), (r"\belevate\b", "lift"),
    (r"\bfoster\b", "build"), (r"\bpivotal\b", "key"), (r"\bseamless(ly)?\b", "smooth\\1"),
    (r"\brobust\b", "solid"), (r"\bvital\b", "important"), (r"\bplethora of\b", "lots of"),
    (r"\bmyriad\b", "many"), (r"\bharness\b", "use"), (r"\bcutting-edge\b", "modern"),
    (r"\bwhen it comes to\b", "for"), (r"\s—\s", ", "), (r"—", ", "),
    (r"\bcolor\b", "colour"), (r"\borganiz", "organis"), (r"\brealiz", "realis"), (r"\bcenter\b", "centre"),
    (r"\bmath\b", "maths"),
]


def rule_based_humanize(text):
    out = []
    for line in text.splitlines():
        if re.match(r"^\s*https?://", line):
            out.append(line); continue
        for pat, rep in _RULES:
            line = re.sub(pat, rep, line, flags=re.I)
        line = re.sub(r"(^|[.!?]\s+|^#+\s+|^[-*]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), line)
        out.append(re.sub(r"[ \t]{2,}", " ", line).rstrip())
    return "\n".join(out).strip()


def cleanup_cliches(text, tone, api_key=None):
    """Second pass only if banned phrases slipped through."""
    left = cliche_hits(text)
    if not left:
        return text, []
    try:
        fixed, _ = ask(f"Remove these words or phrases naturally ({', '.join(left)}). Keep everything else, "
                       f"including links. Return only the Markdown:\n{text}",
                       system=humanizer_system(tone), temperature=0.4, api_key=api_key)
    except LLMError:
        fixed = rule_based_humanize(text)
    if cliche_hits(fixed):
        fixed = rule_based_humanize(fixed)
    return fixed, left


# ───────────────────────── metrics ─────────────────────────
def plain(md):
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", md)
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*]\s+", "", t, flags=re.M)
    return re.sub(r"[*_`>]", "", t)


def cliche_hits(text):
    low = text.lower()
    return [c for c in AI_CLICHES if re.search(r"(?<![a-z])" + re.escape(c) + r"(?![a-z])", low)]


def _syllables(word):
    w = word.lower()
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups) - (1 if w.endswith("e") and len(groups) > 1 else 0)
    return max(1, n)


def text_metrics(md):
    p = plain(md)
    sents = [s for s in re.split(r"(?<=[.!?])\s+|\n+", p) if len(s.split()) >= 3]
    words = re.findall(r"[A-Za-z']+", p)
    lens = [len(s.split()) for s in sents] or [0]
    syl = sum(_syllables(w) for w in words) or 1
    flesch = 206.835 - 1.015 * (len(words) / max(1, len(sents))) - 84.6 * (syl / max(1, len(words)))
    return {"Words": len(words), "AI cliches": len(cliche_hits(md)),
            "Avg sentence length": round(statistics.mean(lens), 1),
            "Sentence variety": round(statistics.pstdev(lens), 1),
            "Readability (Flesch)": round(flesch), "Em dashes": md.count("—")}


# ====================================================================================================
# THEME & ANIMATIONS
# ====================================================================================================
def _flat(s):
    return "".join(line.strip() for line in s.splitlines())


def esc(s):
    return _h.escape(str(s))


ICONS = {
    "research": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "strategy": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.2"/>',
    "draft": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    "humanize": '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9Z"/><path d="M19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7Z"/>',
    "publish": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6"/><path d="m9 15 2 2 4-4"/>',
    "lock": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v5"/><path d="M12 16h.01"/>',
}


def icon(name, size=20):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')


CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');
:root{--bg:#0A0F1E;--panel:#0F1629;--panel2:#131C33;--line:#1F2A44;--line2:#2A3758;--ink:#E7ECF6;--mute:#8C98B3;
--accent:#5B7CFA;--accent2:#22C3E6;--ok:#2FBF8F;--warn:#E9A23B;--bad:#E5604D}
html,body,.stApp,button,input,textarea{font-family:'Inter',system-ui,-apple-system,sans-serif!important}
.stApp{background:var(--bg);color:var(--ink)}
.stApp:before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
background:radial-gradient(60% 40% at 80% -10%,rgba(91,124,250,.16),transparent 60%),
radial-gradient(50% 35% at 0% 0%,rgba(34,195,230,.08),transparent 60%)}
[data-testid="stHeader"]{background:transparent}
[data-testid="stDecoration"],footer{display:none}
/* top navigation */
.sx-nav-wrap{margin:-6px 0 16px}
div[data-testid="stHorizontalBlock"]:has(.sx-navmark) .stButton>button{background:transparent;border:1px solid var(--line2);color:var(--mute);font-weight:500;min-height:38px}
div[data-testid="stHorizontalBlock"]:has(.sx-navmark) .stButton>button[kind="primary"]{background:rgba(91,124,250,.16);border-color:rgba(91,124,250,.55);color:#fff;box-shadow:none}
.block-container{padding-top:2rem;max-width:1240px;position:relative;z-index:1}
[data-testid="stSidebar"]{background:#0B1122;border-right:1px solid var(--line)}
[data-testid="stSidebar"] .block-container{padding-top:1.4rem}
h1,h2,h3,h4{color:var(--ink);letter-spacing:-.015em;font-weight:650}
p,li,label{color:var(--ink)}
.stTextInput input,.stTextArea textarea,.stNumberInput input,[data-baseweb="select"]>div{background:var(--panel)!important;
border:1px solid var(--line2)!important;border-radius:10px!important;color:var(--ink)!important}
.stTextInput input:focus,.stTextArea textarea:focus{border-color:var(--accent)!important;box-shadow:0 0 0 3px rgba(91,124,250,.18)!important}
.stButton>button,.stDownloadButton>button{border-radius:10px;font-weight:600;border:1px solid var(--line2);background:var(--panel2);
color:var(--ink);transition:all .2s ease;min-height:42px}
.stButton>button:hover,.stDownloadButton>button:hover{border-color:var(--accent);color:#fff;transform:translateY(-1px)}
.stButton>button[kind="primary"],.stDownloadButton>button[kind="primary"],[data-testid="stFormSubmitButton"]>button{border:0;color:#fff;
background:linear-gradient(100deg,#4B6BF5,#5B7CFA 40%,#2FA9E0);box-shadow:0 6px 22px rgba(91,124,250,.28)}
[data-testid="stSidebar"] .stButton>button{justify-content:flex-start;background:transparent;border:1px solid transparent;color:var(--mute);font-weight:500}
[data-testid="stSidebar"] .stButton>button>div,[data-testid="stSidebar"] .stButton>button p{justify-content:flex-start;text-align:left;width:100%}
[data-testid="stSidebar"] .stButton>button{padding-left:14px}
[data-testid="stSidebar"] .stButton>button:hover{background:var(--panel2);color:var(--ink);transform:none}
[data-testid="stSidebar"] .stButton>button[kind="primary"]{background:rgba(91,124,250,.14);border:1px solid rgba(91,124,250,.45);color:#fff;box-shadow:none}
[data-testid="stExpander"]{background:var(--panel);border:1px solid var(--line)!important;border-radius:12px}
[data-testid="stTabs"] button[role="tab"]{font-weight:600}
[data-testid="stTabs"] h1{font-size:30px!important;line-height:1.25}[data-testid="stTabs"] h2{font-size:22px!important;margin-top:1.2em}
[data-testid="stTabs"] h3{font-size:17px!important}[data-testid="stTabs"] p,[data-testid="stTabs"] li{font-size:15.5px;line-height:1.75;color:#D5DCEB}
[data-testid="stTabs"] a{color:#8FB0FF}
[data-testid="stCodeBlock"] pre{background:#0B1224!important;border:1px solid var(--line);border-radius:10px}
/* brand + header */
.sx-brand{display:flex;align-items:center;gap:10px;margin:0 0 18px 4px}
.sx-mark{width:34px;height:34px;border-radius:9px;display:grid;place-items:center;font-weight:700;color:#fff;
background:linear-gradient(135deg,#4B6BF5,#22C3E6);box-shadow:0 4px 16px rgba(91,124,250,.35)}
.sx-bn{font-weight:650;font-size:15px;line-height:1.15}.sx-bs{font-size:11.5px;color:var(--mute)}
.sx-navlabel{font-size:10.5px;letter-spacing:.12em;text-transform:uppercase;color:#5E6B88;margin:14px 0 6px 6px}
.sx-head{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:18px}
.sx-h1{font-size:26px;font-weight:700;margin:0;letter-spacing:-.02em}
.sx-sub{color:var(--mute);font-size:14px;margin-top:4px}
.sx-chips{display:flex;gap:8px;flex-wrap:wrap}
.sx-chip{display:flex;align-items:center;gap:7px;font-size:12px;padding:6px 11px;border-radius:999px;border:1px solid var(--line2);
background:var(--panel);color:var(--mute)}.sx-chip b{color:var(--ink);font-weight:600}
.sx-dot{width:7px;height:7px;border-radius:50%}.sx-dot.on{background:var(--ok);box-shadow:0 0 0 3px rgba(47,191,143,.15);animation:breath 2s infinite}
.sx-dot.off{background:#56617E}.sx-dot.warn{background:var(--warn)}
@keyframes breath{50%{box-shadow:0 0 0 6px rgba(47,191,143,0)}}
/* card */
.sx-card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin:0 0 14px;position:relative;overflow:hidden}
.sx-card.live:after{content:"";position:absolute;left:0;right:0;top:0;height:2px;background:linear-gradient(90deg,transparent,var(--accent),var(--accent2),transparent);
background-size:200% 100%;animation:scan 1.6s linear infinite}
@keyframes scan{from{background-position:200% 0}to{background-position:-200% 0}}
.sx-label{display:flex;align-items:center;gap:8px;font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--mute);font-weight:600;margin-bottom:10px}
.sx-eq{display:inline-flex;gap:2px;align-items:flex-end;height:10px}.sx-eq i{width:2px;background:var(--accent2);animation:eq 1s ease-in-out infinite}
.sx-eq i:nth-child(2){animation-delay:.15s}.sx-eq i:nth-child(3){animation-delay:.3s}.sx-eq i:nth-child(4){animation-delay:.45s}
@keyframes eq{0%,100%{height:3px}50%{height:10px}}
/* pipeline */
.sx-pipe{display:flex;align-items:stretch;background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px;margin-bottom:10px}
.sx-node{flex:1;min-width:0;display:flex;gap:11px;align-items:center;padding:10px 12px;border-radius:12px;border:1px solid transparent;transition:all .35s ease}
.sx-ic{width:38px;height:38px;flex:none;border-radius:10px;display:grid;place-items:center;color:#6E7B99;background:var(--panel2);border:1px solid var(--line2);position:relative;transition:all .35s}
.sx-nt{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sx-ns{font-size:11.5px;color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sx-node.active{background:rgba(91,124,250,.08);border-color:rgba(91,124,250,.35)}
.sx-node.active .sx-ic{color:#fff;background:linear-gradient(135deg,#4B6BF5,#22A7E0);border-color:transparent}
.sx-node.active .sx-ic:after{content:"";position:absolute;inset:-5px;border-radius:13px;border:2px solid transparent;border-top-color:var(--accent2);animation:spin .9s linear infinite}
.sx-node.active .sx-ns{color:var(--accent2)}
.sx-node.done .sx-ic{color:var(--ok);background:rgba(47,191,143,.1);border-color:rgba(47,191,143,.35)}
.sx-node.done .sx-ns{color:var(--ok)}
.sx-node.error .sx-ic{color:var(--bad);border-color:rgba(229,96,77,.5)}.sx-node.error .sx-ns{color:var(--bad)}
.sx-link{flex:0 0 34px;align-self:center;height:2px;background:var(--line2);position:relative;overflow:hidden;border-radius:2px}
.sx-link.flow:after{content:"";position:absolute;top:0;bottom:0;width:40%;background:linear-gradient(90deg,transparent,var(--accent2),transparent);animation:move 1s linear infinite}
.sx-link.done{background:var(--ok)}
@keyframes move{from{left:-40%}to{left:100%}}
@keyframes spin{to{transform:rotate(360deg)}}
.sx-progress{height:4px;background:var(--line);border-radius:4px;overflow:hidden;margin:0 0 18px}
.sx-progress i{display:block;height:100%;border-radius:4px;background:linear-gradient(90deg,#4B6BF5,#22C3E6,#4B6BF5);background-size:200% 100%;
animation:scan 2s linear infinite;transition:width .6s ease}
/* activity log */
.sx-log{font-family:'JetBrains Mono',monospace;font-size:11.5px;line-height:1.75;color:#AAB5CE;max-height:230px;overflow:auto}
.sx-log div{display:flex;gap:10px;animation:fadein .35s ease}
.sx-log span.t{color:#56617E;flex:none}.sx-log span.ok{color:var(--ok);flex:none}
.sx-log div:first-child span.ok{color:var(--accent2);animation:breathtxt 1s infinite}
@keyframes fadein{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}
@keyframes breathtxt{50%{opacity:.35}}
/* live writer */
.sx-writer{font-size:13.5px;line-height:1.7;color:#C9D2E6;max-height:420px;overflow:auto}
.sx-writer:after{content:"";display:inline-block;width:7px;height:15px;margin-left:2px;vertical-align:-2px;background:var(--accent2);animation:breathtxt .8s step-end infinite}
.sx-writer.done:after{display:none}
.sx-writer .w1{font-size:18px;font-weight:700;color:#fff;margin:2px 0 6px}.sx-writer .w2{font-size:15px;font-weight:650;color:#fff;margin:10px 0 3px}
.sx-writer .w3{font-weight:600;color:#E7ECF6;margin:8px 0 2px}.sx-writer .wl{padding-left:16px;position:relative}
.sx-writer .wl:before{content:"";position:absolute;left:4px;top:.75em;width:5px;height:5px;border-radius:50%;background:var(--accent)}
.sx-writer .wsp{height:6px}.sx-writer .lk{color:#8FB0FF;border-bottom:1px solid rgba(143,176,255,.4)}
.sx-writer>div:last-child{display:inline}
/* kpis */
.sx-kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:4px 0 14px}
.sx-kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.sx-kpi .v{font-size:22px;font-weight:700}.sx-kpi .l{font-size:11.5px;color:var(--mute);margin-top:2px}
.sx-kpi .v.ok{color:var(--ok)}.sx-kpi .v.warn{color:var(--warn)}
/* chips list */
.sx-tags{display:flex;flex-wrap:wrap;gap:6px}.sx-tag{font-size:12px;padding:4px 9px;border-radius:7px;background:var(--panel2);border:1px solid var(--line2);color:#C9D2E6}
.sx-tag.p{background:rgba(91,124,250,.15);border-color:rgba(91,124,250,.45);color:#fff}
/* empty + locked */
.sx-empty{text-align:center;padding:40px 18px;color:var(--mute)}
.sx-empty .ic{width:46px;height:46px;margin:0 auto 12px;border-radius:12px;display:grid;place-items:center;background:var(--panel2);border:1px solid var(--line2);color:var(--accent)}
.sx-lock{padding:36px 28px}.sx-lock ul{color:var(--mute);line-height:1.9;margin:12px 0 0 0}
.sx-phase{display:inline-block;font-size:11px;font-weight:600;letter-spacing:.06em;padding:3px 9px;border-radius:6px;background:rgba(233,162,59,.12);color:var(--warn);border:1px solid rgba(233,162,59,.35)}
.sx-check{display:flex;gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--line);font-size:13.5px}
.sx-check:last-child{border-bottom:0}.sx-check .s{width:22px;height:22px;border-radius:6px;display:grid;place-items:center;flex:none}
.sx-check .s.ok{background:rgba(47,191,143,.12);color:var(--ok)}.sx-check .s.no{background:rgba(233,162,59,.12);color:var(--warn)}
.sx-check .d{margin-left:auto;color:var(--mute);font-size:12px}
.sx-src a{color:#8FB0FF;text-decoration:none}.sx-src a:hover{text-decoration:underline}
.sx-src div{padding:7px 0;border-bottom:1px solid var(--line);font-size:13px}
@media (max-width:900px){.sx-pipe{flex-direction:column;gap:4px}.sx-link{flex:0 0 14px;width:2px;height:14px;margin-left:30px;align-self:flex-start}
.sx-link.flow:after{width:100%;height:40%;animation:movey 1s linear infinite}.sx-kpis{grid-template-columns:repeat(2,1fr)}}
@keyframes movey{from{top:-40%}to{top:100%}}
</style>
"""


def inject():
    st.markdown(CSS, unsafe_allow_html=True)


def brand_block(brand, tagline):
    initial = esc(brand[:1].upper())
    st.markdown(_flat(f"""<div class="sx-brand"><div class="sx-mark">{initial}</div>
    <div><div class="sx-bn">{esc(brand)}</div><div class="sx-bs">{esc(tagline)}</div></div></div>"""),
                unsafe_allow_html=True)


def header(title, subtitle, chips):
    c = "".join(f'<span class="sx-chip"><span class="sx-dot {state}"></span>{esc(k)} <b>{esc(v)}</b></span>'
                for k, v, state in chips)
    st.markdown(_flat(f"""<div class="sx-head"><div><div class="sx-h1">{esc(title)}</div>
    <div class="sx-sub">{esc(subtitle)}</div></div><div class="sx-chips">{c}</div></div>"""), unsafe_allow_html=True)


STAGES = [("research", "Research", "Live web + search demand"), ("strategy", "SEO Strategy", "Keywords, outline, meta"),
          ("draft", "Draft", "Expert article"), ("humanize", "Humanize", "Natural voice + polish"),
          ("publish", "Publish Pack", "QA, schema, PDF")]
STATUS = {"idle": None, "active": "In progress", "done": "Complete", "error": "Needs attention"}


def pipeline(states, progress=None):
    parts = []
    for i, (key, title, sub) in enumerate(STAGES):
        s = states.get(key, "idle")
        ic = icon("check" if s == "done" else "alert" if s == "error" else key)
        parts.append(f'<div class="sx-node {s}"><div class="sx-ic">{ic}</div><div style="min-width:0">'
                     f'<div class="sx-nt">{esc(title)}</div><div class="sx-ns">{esc(STATUS[s] or sub)}</div></div></div>')
        if i < len(STAGES) - 1:
            nxt = STAGES[i + 1][0]
            link = "done" if s == "done" and states.get(nxt) in ("done", "active", "error") else \
                   "flow" if s == "done" else ""
            parts.append(f'<div class="sx-link {link}"></div>')
    bar = f'<div class="sx-progress"><i style="width:{progress}%"></i></div>' if progress is not None else ""
    return f'<div class="sx-pipe">{"".join(parts)}</div>{bar}'


def card(inner, label=None, live=False, label_extra=""):
    eq = '<span class="sx-eq"><i></i><i></i><i></i><i></i></span>' if live else ""
    lab = f'<div class="sx-label">{eq}{esc(label)}{label_extra}</div>' if label else ""
    return f'<div class="sx-card{" live" if live else ""}">{lab}{inner}</div>'


def activity(lines, running=True):
    rows = "".join(f'<div><span class="t">{esc(t)}</span><span class="ok">{"›" if running else "✓"}</span>'
                   f'<span>{esc(m)}</span></div>' for t, m in reversed(lines[-40:]))
    return card(f'<div class="sx-log">{rows}</div>', "Activity", live=running)


def _md_lite(text):
    """Readable live preview: headings, bullets, bold and links rendered; no raw Markdown symbols."""
    import re as _re
    out = []
    for line in text.replace("\r", "").split("\n"):
        e = esc(line)
        e = _re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)?", r'<span class="lk">\1</span>', e)
        e = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", e)
        m = _re.match(r"^(#{1,3})\s+(.*)$", e)
        if m:
            out.append(f'<div class="w{len(m.group(1))}">{m.group(2)}</div>')
        elif _re.match(r"^\s*[-*]\s+", e):
            out.append('<div class="wl">' + _re.sub(r"^\s*[-*]\s+", "", e) + "</div>")
        elif e.strip():
            out.append(f"<div>{e}</div>")
        else:
            out.append('<div class="wsp"></div>')
    return "".join(out)


def writer(text, label, done=False):
    body = _md_lite(text)
    return card(f'<div class="sx-writer{" done" if done else ""}">{body}</div>', label, live=not done)


def kpis(items):
    cells = "".join(f'<div class="sx-kpi"><div class="v {cls}">{esc(v)}</div><div class="l">{esc(l)}</div></div>'
                    for v, l, cls in items)
    return f'<div class="sx-kpis">{cells}</div>'


def tags(words, primary=None):
    return '<div class="sx-tags">' + "".join(
        f'<span class="sx-tag{" p" if primary and w.lower() == primary.lower() else ""}">{esc(w)}</span>' for w in words) + "</div>"


def checklist(rows):
    out = []
    for r in rows:
        ok = r["Status"] == "Pass"
        out.append(f'<div class="sx-check"><span class="s {"ok" if ok else "no"}">{icon("check" if ok else "alert", 14)}</span>'
                   f'<span>{esc(r["Check"])}</span><span class="d">{esc(r["Detail"])}</span></div>')
    return "".join(out)


def sources_list(items):
    return '<div class="sx-src">' + "".join(
        f'<div><a href="{esc(i["url"])}" target="_blank" rel="noopener">{esc(i.get("title") or i["url"])}</a>'
        f'<div style="color:#5E6B88;font-size:11.5px;border:0;padding:2px 0 0">{esc(i.get("domain", ""))}</div></div>'
        for i in items) + "</div>"


def empty_state(title, text, ic="research"):
    return card(f'<div class="sx-empty"><div class="ic">{icon(ic, 22)}</div><div style="color:#E7ECF6;font-weight:600;'
                f'margin-bottom:4px">{esc(title)}</div><div style="font-size:13.5px">{esc(text)}</div></div>')


def locked_panel(phase, title, items):
    lis = "".join(f"<li>{esc(i)}</li>" for i in items)
    st.markdown(card(_flat(f"""<div class="sx-lock"><div style="display:flex;align-items:center;gap:12px">
    <div class="sx-ic" style="color:#8C98B3">{icon('lock')}</div><div><div style="font-size:18px;font-weight:650">{esc(title)}</div>
    <span class="sx-phase">PHASE {phase} · AWAITING SIGN-OFF</span></div></div><ul>{lis}</ul></div>""")),
                unsafe_allow_html=True)


def now():
    return _dt.datetime.now().strftime("%H:%M:%S")


# ====================================================================================================
# PDF EXPORT
# ====================================================================================================
_FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", os.path.join(os.path.dirname(__file__), "fonts")]


def _register_fonts():
    """DejaVu (supports ₹ and curly quotes) if available, else Helvetica."""
    for d in _FONT_DIRS:
        reg, bold = os.path.join(d, "DejaVuSans.ttf"), os.path.join(d, "DejaVuSans-Bold.ttf")
        if os.path.exists(reg) and os.path.exists(bold):
            try:
                pdfmetrics.registerFont(TTFont("Body", reg))
                pdfmetrics.registerFont(TTFont("Body-Bold", bold))
                obl = os.path.join(d, "DejaVuSans-Oblique.ttf")
                pdfmetrics.registerFont(TTFont("Body-Italic", obl if os.path.exists(obl) else reg))
                pdfmetrics.registerFontFamily("Body", normal="Body", bold="Body-Bold", italic="Body-Italic",
                                              boldItalic="Body-Bold")
                return "Body", "Body-Bold", True
            except Exception:
                pass
    return "Helvetica", "Helvetica-Bold", False


FONT, FONT_BOLD, UNICODE_OK = _register_fonts()
INK, MUTED, LINK = colors.HexColor("#1F2328"), colors.HexColor("#5B6470"), colors.HexColor("#1A56C9")


def make_styles():
    """All paragraph styles defined up front."""
    def ps(name, size, leading, bold=False, color=INK, **extra):
        return ParagraphStyle(name, fontName=FONT_BOLD if bold else FONT, fontSize=size, leading=leading,
                              textColor=color, alignment=TA_LEFT, **extra)
    return {
        "title": ps("title", 21, 27, bold=True, spaceAfter=6),
        "byline": ps("byline", 9.5, 13, color=MUTED, spaceAfter=14),
        "h2": ps("h2", 14.5, 19, bold=True, spaceBefore=14, spaceAfter=6),
        "h3": ps("h3", 12, 16, bold=True, spaceBefore=10, spaceAfter=4),
        "body": ps("body", 11, 16.5, spaceAfter=8),
        "bullet": ps("bullet", 11, 16, spaceAfter=2),
        "quote": ps("quote", 11, 16, color=MUTED, leftIndent=14, spaceAfter=8),
        "meta": ps("meta", 9.5, 13.5, color=MUTED, spaceAfter=2),
    }


def _inline(text):
    """Markdown inline → ReportLab mini-markup (escaped first)."""
    t = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if not UNICODE_OK:
        t = (t.replace("₹", "Rs. ").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
             .replace("—", ", ").replace("–", "-").replace("…", "..."))
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", rf'<link href="\2" color="{LINK.hexval()}">\1</link>', t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", t)
    t = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<i>\1</i>", t)
    t = re.sub(r"`([^`]+)`", r'<font face="Courier">\1</font>', t)
    return t


def markdown_to_flowables(md, st):
    """Headings, paragraphs, bullet/numbered lists, quotes and rules."""
    flow, para, items, kind = [], [], [], None
    title = None

    def flush_para():
        if para:
            flow.append(Paragraph(_inline(" ".join(para)), st["body"]))
            para.clear()

    def flush_list():
        nonlocal kind
        if items:
            flow.append(ListFlowable([ListItem(Paragraph(_inline(i), st["bullet"]), leftIndent=14) for i in items],
                                     bulletType="1" if kind == "ol" else "bullet", start=1 if kind == "ol" else "•", leftIndent=16,
                                     bulletFontName=FONT, bulletFontSize=9 if kind != "ol" else 10.5,
                                     bulletColor=INK, spaceAfter=8, **({"bulletFormat": "%s."} if kind == "ol" else {})))
            items.clear()
        kind = None

    lines = md.splitlines()
    for i, raw in enumerate(lines):
        line = raw.rstrip()
        s = line.strip()
        if not s:
            flush_para(); flush_list()
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            flush_para(); flush_list()
            level, text = len(m.group(1)), m.group(2).strip().strip("#").strip()
            if level == 1 and title is None:
                title = text
            elif level <= 2:
                flow.append(Paragraph(_inline(text), st["h2"]))
            else:
                flow.append(Paragraph(_inline(text), st["h3"]))
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            flush_para(); flush_list()
            flow.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#D0D5DD"), spaceBefore=6, spaceAfter=10))
            continue
        bm = re.match(r"^[-*•]\s+(.*)$", s)
        nm = re.match(r"^\d+[.)]\s+(.*)$", s)
        if bm or nm:
            flush_para()
            new_kind = "ul" if bm else "ol"
            if kind and kind != new_kind:
                flush_list()
            kind = new_kind
            items.append((bm or nm).group(1))
            continue
        if s.startswith(">"):
            flush_para(); flush_list()
            flow.append(Paragraph(_inline(s.lstrip("> ")), st["quote"]))
            continue
        if items and raw.startswith((" ", "\t")):      # wrapped list line
            items[-1] += " " + s
            continue
        flush_list()
        para.append(s)
    flush_para(); flush_list()
    # keep each heading with the block after it
    out = []
    for f in flow:
        if out and isinstance(out[-1], Paragraph) and out[-1].style.name in ("h2", "h3"):
            out[-1] = KeepTogether([out[-1], f])
        else:
            out.append(f)
    return title, out


class NumberedCanvas(rl_canvas.Canvas):
    """Adds 'Page X of Y' + site footer once total page count is known."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self.setFont(FONT, 8.5)
            self.setFillColor(MUTED)
            left = cfg.SITE_URL.replace("https://", "").replace("http://", "") or cfg.BRAND
            self.drawString(2.3 * cm, 1.3 * cm, left)
            self.drawRightString(A4[0] - 2.3 * cm, 1.3 * cm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


def build_pdf(markdown_text, meta=None, include_meta=False, author=None, references=None, seo=None):
    """PDF bytes: the article, then References (real source URLs) and an optional SEO details page."""
    meta = meta or {}
    st = make_styles()
    title, body = markdown_to_flowables(markdown_text, st)
    title = title or meta.get("meta_title") or f"{cfg.BRAND} article"
    story = [Paragraph(_inline(title), st["title"]),
             Paragraph(f"{_inline(author or cfg.PDF_AUTHOR)} · {dt.date.today().strftime('%d %B %Y')}", st["byline"])]
    story += body
    if references:
        ref_block = [Paragraph("References", st["h2"])]
        items = [ListItem(Paragraph(f'{_inline(r.get("title") or r["url"])}<br/>'
                                    f'<link href="{_inline(r["url"])}" color="{LINK.hexval()}">{_inline(r["url"][:95])}</link>',
                                    st["meta"]), leftIndent=14) for r in references if r.get("url")]
        if items:
            ref_block.append(ListFlowable(items, bulletType="1", start=1, leftIndent=16, bulletFontName=FONT,
                                          bulletFontSize=9, bulletFormat="%s."))
            story.append(KeepTogether(ref_block))
    if include_meta and (meta or seo):
        story.append(PageBreak())
        story.append(Paragraph("SEO details", st["h2"]))
        rows = [("Meta title", meta.get("meta_title", "")), ("Meta description", meta.get("meta_description", "")),
                ("URL slug", meta.get("slug", ""))]
        if seo:
            rows += [("Primary keyword", seo.get("primary_keyword", "")),
                     ("Secondary keywords", ", ".join(seo.get("secondary_keywords", []))),
                     ("Search intent", seo.get("search_intent", "")), ("Quality score", seo.get("quality", ""))]
        for label, val in rows:
            if val:
                story.append(Paragraph(f"<b>{label}:</b> {_inline(str(val))}", st["body"]))
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=2.3 * cm, rightMargin=2.3 * cm, topMargin=2.2 * cm,
                            bottomMargin=2.2 * cm, title=title, author=author or cfg.PDF_AUTHOR,
                            subject=meta.get("meta_description", ""), creator=cfg.BRAND, producer=cfg.BRAND,
                            keywords=meta.get("slug", ""))
    doc.build(story, canvasmaker=NumberedCanvas)
    return buf.getvalue()


def pdf_filename(meta, title_fallback="sehyog-article"):
    slug = (meta or {}).get("slug") or title_fallback
    slug = re.sub(r"[^a-z0-9-]+", "-", slug.lower()).strip("-")[:70] or "sehyog-article"
    return f"{slug}.pdf"


# ====================================================================================================
# DEEP RESEARCH
# ====================================================================================================
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36", "Accept-Language": "en-GB,en;q=0.9"}
HOST = urlparse(cfg.SITE_URL).netloc.replace("www.", "")


# ───────────────────────── 1 · keyword demand (Google + DuckDuckGo autocomplete) ─────────────────────────
def _google_suggest(q):
    r = requests.get("https://suggestqueries.google.com/complete/search",
                     params={"client": "firefox", "hl": "en-GB", "gl": "gb", "q": q}, headers=UA, timeout=3)
    r.raise_for_status()
    data = json.loads(r.content.decode("utf-8", "ignore"))
    return [s for s in data[1] if isinstance(s, str)]


def _ddg_suggest(q):
    r = requests.get("https://duckduckgo.com/ac/", params={"q": q, "kl": "uk-en", "type": "list"},
                     headers=UA, timeout=3)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
        return [s for s in data[1] if isinstance(s, str)]
    return [d.get("phrase", "") for d in data if isinstance(d, dict)]


def keyword_demand(topic, seed_kw=None, log=lambda *_: None):
    """Collect real autocomplete suggestions around the topic. Returns list of dicts sorted by signal."""
    base = (seed_kw or topic).lower().strip()
    seeds = [base, f"how to {base}", f"best {base}", f"{base} uk", f"{base} for", f"what is {base}",
             f"{base} tips", f"{base} vs", f"{base} near me", f"{base} {cfg.YEAR}"]
    counts, source_used = {}, set()

    def fetch(seed):
        for name, fn in (("Google", _google_suggest), ("DuckDuckGo", _ddg_suggest)):
            try:
                got = fn(seed)
                if got:
                    return name, got
            except Exception:
                continue
        return None, []

    with cf.ThreadPoolExecutor(max_workers=8) as ex:       # all lookups at once
        results = list(ex.map(fetch, seeds))
    for name, got in results:
        if name:
            source_used.add(name)
        for rank, g in enumerate(got[:10]):
            g = re.sub(r"\s+", " ", g.lower()).strip()
            if len(g) < 4:
                continue
            counts.setdefault(g, {"keyword": g, "hits": 0, "best_rank": 99})
            counts[g]["hits"] += 1
            counts[g]["best_rank"] = min(counts[g]["best_rank"], rank + 1)
    tokens = set(re.findall(r"[a-z0-9+]+", base))
    rows = []
    for k in counts.values():
        overlap = len(tokens & set(re.findall(r"[a-z0-9+]+", k["keyword"])))
        k["signal"] = round(k["hits"] * 3 + (11 - min(k["best_rank"], 10)) + overlap * 2, 1)
        rows.append(k)
    rows.sort(key=lambda r: -r["signal"])
    log(f"Keyword demand: {len(rows)} live search suggestions ({', '.join(sorted(source_used)) or 'no source reachable'})")
    return rows[:40]


# ───────────────────────── 2 · grounded web research ─────────────────────────
RESEARCH_SYSTEM = f"""You are a senior education researcher for {cfg.BRAND} ({cfg.SITE_URL}). {cfg.ABOUT}
Research with Google Search. Market: {cfg.MARKET}. Prefer official and authoritative UK sources
(gov.uk, exam boards such as AQA, Pearson Edexcel, OCR, WJEC, GL Assessment, CEM, school/consortium sites, BBC Bitesize).
Be precise: give exact dates, figures and names only when a source supports them. Never invent facts."""


def research_prompt(topic, audience):
    return f"""Topic: {topic}
Audience: {audience}
Write a research brief with these exact sections (Markdown, bullet points):
## Key facts
(8-14 specific, current, verifiable facts: dates, formats, scoring, requirements, changes for {cfg.YEAR}/{cfg.YEAR + 1})
## Questions people ask
(8-12 real questions parents and students search for)
## What top-ranking pages cover
(main angles and subtopics competitors use)
## Content gaps to win
(5-8 angles competitors miss that {cfg.BRAND} can own)
## UK specifics
(regional differences, exam boards, timelines)"""


def grounded_research(topic, audience, log=lambda *_: None, api_key=None):
    text, sources = ai.ask(research_prompt(topic, audience), system=RESEARCH_SYSTEM, temperature=0.3,
                           grounded=True, api_key=api_key)
    log(f"Live web research: {len(sources)} sources consulted" if sources else
        "Research brief ready (live search grounding is not enabled on this key)")
    return text, sources


# ───────────────────────── 3 · competitor pages ─────────────────────────
def _page_outline(src):
    """Resolve a grounding redirect and read the real page: final URL, title, description, headings."""
    try:
        r = requests.get(src["uri"], headers=UA, timeout=6, allow_redirects=True)
        if r.status_code != 200 or "html" not in r.headers.get("Content-Type", ""):
            return None
        soup = BeautifulSoup(r.text, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else src.get("title", "")
        md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        heads = [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2", "h3"])][:25]
        for tag in soup(["script", "style", "nav", "header", "footer", "noscript"]):
            tag.decompose()
        body = soup.get_text(" ", strip=True)
        words = len(body.split())
        return {"url": r.url, "domain": urlparse(r.url).netloc.replace("www.", ""), "title": title[:140],
                "description": (md.get("content") or "").strip()[:220] if md else "",
                "headings": [h for h in heads if 3 < len(h) < 140], "words": words, "text": body[:60000]}
    except Exception:
        return None


def analyse_sources(sources, log=lambda *_: None, limit=8):
    pages = []
    if not sources:
        return pages
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(_page_outline, sources[:limit]):
            if res:
                pages.append(res)
    log(f"Competitor analysis: read {len(pages)} of {min(len(sources), limit)} ranking pages")
    return pages


# ───────────────────────── 4 · Sehyog internal pages ─────────────────────────
@st.cache_data(ttl=3600, show_spinner=False)
def cached_site_pages():
    return site_pages(None)


def site_pages(sources=None, log=lambda *_: None):
    """Configured pages + any real sehyog.co.uk URLs surfaced by search + sitemap (if it is real XML)."""
    pages = {u: t for t, u in cfg.KNOWN_PAGES}
    try:
        r = requests.get(cfg.SITEMAP_URL, headers=UA, timeout=8)
        if r.status_code == 200 and "<urlset" in r.text[:2000]:
            for loc in re.findall(r"<loc>(.*?)</loc>", r.text)[:200]:
                slug = urlparse(loc).path.strip("/").split("/")[-1].replace("-", " ").strip()
                pages.setdefault(loc.strip(), slug.title() or cfg.BRAND)
    except Exception:
        pass
    if len(pages) < 3:                       # Angular SPA without a sitemap → read routes from the JS bundle
        for path in angular_routes(log):
            pages.setdefault(f"{cfg.SITE_URL}/{path}", nice_title(path))
    for s in (sources or []):
        u = s.get("url") or ""
        if HOST in urlparse(u).netloc:
            pages.setdefault(u, s.get("title") or cfg.BRAND)
    log(f"Internal links: {len(pages)} Sehyog page(s) available for linking")
    return [{"title": t, "url": u} for u, t in pages.items()]


# Topics must serve Sehyog's services to help rankings
SERVICE_TERMS = re.compile(r"(11\s*\+|11 ?plus|eleven plus|ks2|ks3|key stage|sats|gcse|a[- ]?level|mock|tuition|tutor|"
                           r"exam|revision|grammar school|entrance|maths|english|science|physics|chemistry|biology|"
                           r"verbal reasoning|non-verbal|cem|gl assessment|csse|fsce|year [3-9]|year 1[0-3]|school|"
                           r"results|grade|homework|study|learning|coding|python|ucas|university)", re.I)
SERVICES = "11+ (GL, CEM, CSSE, FSCE), KS2/SATs, KS3, GCSE, A-Level, mock exams, 1-to-1 and group tuition, online and in-person"


def is_on_brand(text):
    return bool(SERVICE_TERMS.search(text or ""))


# ───────────────────────── free web search (no key) → competitor pages for originality ─────────────────────────
SKIP_DOMAINS = re.compile(r"(sehyog\.co\.uk|youtube\.|facebook\.|instagram\.|tiktok\.|pinterest\.|amazon\.|ebay\.|"
                          r"linkedin\.|twitter\.|x\.com|duckduckgo\.|bing\.com|google\.)", re.I)


LAST_SEARCH = {"engine": "none"}


def _ddg(query):
    from urllib.parse import unquote, parse_qs
    r = requests.get("https://html.duckduckgo.com/html/", params={"q": query, "kl": "uk-en"}, headers=UA, timeout=4)
    out = []
    for a in BeautifulSoup(r.text, "html.parser").select("a.result__a"):
        href = a.get("href", "")
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [""])[0])
        out.append(href)
    return out


def _bing(query):
    r = requests.get("https://www.bing.com/search", params={"q": query, "setlang": "en-GB", "cc": "GB"}, headers=UA, timeout=4)
    return [a.get("href", "") for a in BeautifulSoup(r.text, "html.parser").select("li.b_algo h2 a")]


def _mojeek(query):
    r = requests.get("https://www.mojeek.com/search", params={"q": query, "reg": "uk"}, headers=UA, timeout=4)
    return [a.get("href", "") for a in BeautifulSoup(r.text, "html.parser").select("ul.results-standard li a.title, a.ob")]


def web_search(query, n=6):
    """Top organic result URLs from DuckDuckGo, Bing and Mojeek — all queried at the same time. Free, no key."""
    engines = {"DuckDuckGo": _ddg, "Bing": _bing, "Mojeek": _mojeek}
    found, worked = [], []
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(fn, query): name for name, fn in engines.items()}
        for f in cf.as_completed(futs, timeout=6):
            try:
                urls = [u for u in f.result() if u.startswith("http") and not SKIP_DOMAINS.search(u)]
                if urls:
                    worked.append(futs[f]); found += urls
            except Exception:
                pass
    LAST_SEARCH["engine"] = ", ".join(worked) or "search engines blocked"
    return list(dict.fromkeys(found))[:n]


def wikipedia_pages(query, n=2):
    """Plain text of the most relevant Wikipedia articles via the official API (works from cloud servers)."""
    try:
        q = re.sub(r"\b(uk|guide|tips|for|my|your|how|to|the|a)\b", " ", query, flags=re.I)
        r = requests.get("https://en.wikipedia.org/w/api.php", headers={**UA, "User-Agent": "SehyogAIStudio/2.3 (contact via sehyog.co.uk)"},
                         params={"action": "query", "generator": "search", "gsrsearch": q, "gsrlimit": n, "prop": "extracts",
                                 "explaintext": 1, "exlimit": n, "format": "json"}, timeout=6)
        pages = (r.json().get("query") or {}).get("pages", {}).values()
        out = []
        for p in pages:
            text = p.get("extract", "")
            if len(text.split()) > 150:
                title = p.get("title", "")
                out.append({"url": "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"), "domain": "wikipedia.org",
                            "title": title, "description": "", "headings": [], "words": len(text.split()), "text": text[:60000]})
        return out
    except Exception:
        return []


def competitor_pages_for(query, n=5):
    """Top-ranking pages (search engines) + Wikipedia, read in parallel — used for the originality check."""
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        wiki_f = ex.submit(wikipedia_pages, query)
        try:
            urls = web_search(query, n + 2)
        except Exception:
            urls = []
        pages = []
        if urls:
            with cf.ThreadPoolExecutor(max_workers=6) as ex2:
                for res in ex2.map(_page_outline, [{"uri": u, "title": ""} for u in urls]):
                    if res and res.get("words", 0) > 150:
                        pages.append(res)
        wiki = wiki_f.result()
    if wiki:
        LAST_SEARCH["engine"] = (LAST_SEARCH["engine"] + " + Wikipedia") if pages else "Wikipedia"
    return pages[:n] + wiki


# ───────────────────────── trending / breaking topic ideas ─────────────────────────
def news_headlines(points, days=7, per=8):
    """Google News (UK) headlines from the last few days for each focus point. Free RSS, no key."""
    def fetch(pt):
        out = []
        try:
            r = requests.get(f"https://news.google.com/rss/search?q={quote_plus(pt)}+when:{days}d&hl=en-GB&gl=GB&ceid=GB:en",
                             headers=UA, timeout=3)
            for item in re.findall(r"<item>(.*?)</item>", r.text, flags=re.S)[:per]:
                def tag(t):
                    m = re.search(rf"<{t}[^>]*>(.*?)</{t}>", item, flags=re.S)
                    return BeautifulSoup(m.group(1), "html.parser").get_text(" ", strip=True) if m else ""
                title = tag("title")
                out.append({"point": pt, "title": title.rsplit(" - ", 1)[0], "source": tag("source"),
                            "date": tag("pubDate")[:16], "link": tag("link")})
        except Exception:
            pass
        return out
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        rows = [h for hs in ex.map(fetch, points) for h in hs]
    seen, uniq = set(), []
    for h in rows:
        k = h["title"].lower()[:70]
        if h["title"] and k not in seen:
            seen.add(k); uniq.append(h)
    return uniq


def trending_topics(points_text, api_key=None):
    """Hot, current article ideas for the given focus points, built from live UK news + live search demand."""
    points = [p.strip() for p in re.split(r"[,\n]", points_text) if p.strip()][:6] or ["11+ exam", "GCSE", "A-Level"]
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        news_f = ex.submit(news_headlines, points)
        sug_f = ex.submit(lambda: [s for p in points for s in (_safe_suggest(p))][:40])
        news, sugg = news_f.result(), sug_f.result()
    heads = "\n".join(f"- {h['title']} ({h['source']}, {h['date']}) [focus: {h['point']}]" for h in news[:30]) or "- none found"
    prompt = f"""Focus points: {', '.join(points)}
Live UK news from the last 7 days:
{heads}
Live UK search suggestions: {', '.join(sugg) or 'none'}

Suggest 6 blog topics for {cfg.BRAND} that are hot right now: tied to the news above or to rising searches.
STRICT RULES:
- Every topic must directly serve {cfg.BRAND}'s services: {SERVICES}. Ignore news that has nothing to do with these.
- Each topic must target a keyword UK parents or students search, and naturally lead readers to book Sehyog tuition or a mock exam.
- Prefer topics a tuition provider can rank for (guides, timelines, what-it-means explainers), not general news commentary.
Return JSON:
{{"topics": [{{"title": str, "why_now": str (one line, cite the news or trend), "primary_keyword": str,
"service": str (which Sehyog service it promotes), "angle": str, "heat": 1-5,
"type": "breaking" | "trending" | "evergreen-with-news-hook"}}]}}"""
    try:
        data = ai.ask_json(prompt, system=STRATEGY_SYSTEM, temperature=0.7, api_key=api_key, lite=True)
        items = data.get("topics", data) if isinstance(data, dict) else data
        out = []
        for t in items if isinstance(items, list) else []:
            if isinstance(t, dict) and _as_text(t.get("title")):
                out.append({"title": _as_text(t.get("title")), "why_now": _as_text(t.get("why_now")),
                            "keyword": _as_text(t.get("primary_keyword")), "angle": _as_text(t.get("angle")),
                            "heat": max(1, min(5, int(float(t.get("heat") or 3)))) if str(t.get("heat", "3")).replace(".", "").isdigit() else 3,
                            "type": _as_text(t.get("type")) or "trending"})
        out = [t for t in out if is_on_brand(t["title"] + " " + t["keyword"])]      # keep only Sehyog-relevant topics
        if out:
            return out, news
    except Exception:
        pass
    return [{"title": h["title"], "why_now": f"{h['source']} · {h['date']}", "keyword": h["point"], "angle": "",
             "heat": 4, "type": "breaking"} for h in news if is_on_brand(h["title"])][:6], news


def _safe_suggest(q):
    try:
        return _google_suggest(q)[:6]
    except Exception:
        try:
            return _ddg_suggest(q)[:6]
        except Exception:
            return []


ACRONYMS = {"gcse": "GCSE", "ks2": "KS2", "ks3": "KS3", "sats": "SATs", "uk": "UK", "faq": "FAQ", "faqs": "FAQs",
            "ai": "AI", "cem": "CEM", "gl": "GL", "csse": "CSSE", "fsce": "FSCE", "a": "A", "11": "11+"}


def nice_title(path):
    words = re.split(r"[-_/]+", path.strip("/"))
    out = [ACRONYMS.get(w.lower(), w.capitalize()) for w in words if w]
    t = " ".join(out).replace("11+ Plus", "11+")
    return t or cfg.BRAND


def relevant_pages(pages, text, n=8):
    """Rank site pages by word overlap with the topic/keywords; always keep the homepage last."""
    toks = set(re.findall(r"[a-z0-9]+", text.lower().replace("+", " plus ")))
    scored = []
    for p in pages:
        pt = set(re.findall(r"[a-z0-9]+", (p["title"] + " " + urlparse(p["url"]).path).lower().replace("+", " plus ")))
        scored.append((len(toks & pt), p))
    scored.sort(key=lambda x: -x[0])
    return [p for sc, p in scored if sc > 0][:n - 1] + [p for p in pages if urlparse(p["url"]).path in ("", "/")][:1]


SKIP_ROUTES = re.compile(r"(^\*\*|:|login|signin|sign-in|signup|register|admin|dashboard|account|profile|logout|"
                         r"checkout|cart|payment|reset|verify|otp|auth|callback|404|not-found|thank)", re.I)


def angular_routes(log=lambda *_: None):
    """Discover public page routes from the site's compiled Angular bundle (no sitemap needed)."""
    try:
        home = requests.get(cfg.SITE_URL + "/", headers=UA, timeout=8).text
        scripts = re.findall(r'<script[^>]+src="([^"]+\.js)"', home)
        found = []
        for src in scripts[:6]:
            url = src if src.startswith("http") else f"{cfg.SITE_URL}/{src.lstrip('/')}"
            js = requests.get(url, headers=UA, timeout=10).text
            found += re.findall(r'path:\s*["\']([a-zA-Z0-9][a-zA-Z0-9\-/]{2,80})["\']', js)
        routes = []
        for r in dict.fromkeys(found):
            if not SKIP_ROUTES.search(r) and r not in routes:
                routes.append(r)
        if routes:
            log(f"Discovered {len(routes)} site routes from the Angular build")
        return routes[:60]
    except Exception:
        return []


# ───────────────────────── 5 · SEO strategy (JSON) ─────────────────────────
STRATEGY_SYSTEM = f"""You are the head of SEO for {cfg.BRAND} ({cfg.SITE_URL}), UK market, British English.
{cfg.ABOUT}
You build content strategies that outrank competitors: match search intent exactly, use real search demand,
cover every subtopic competitors cover, then add the gaps. Titles and descriptions must be compelling, accurate,
specific and never clickbait. Return valid JSON only."""


def strategy_prompt(topic, audience, ctype, words, research, keywords, competitors, focus_kw):
    kw_list = ", ".join(k["keyword"] for k in keywords[:30]) or "none available"
    comp = "\n".join(f"- {c['domain']}: {c['title']} | H: {'; '.join(c['headings'][:8])}" for c in competitors[:6]) \
        or "- none read"
    return f"""Topic: {topic}
Content type: {ctype}; target length about {words} words; audience: {audience}
{"Required primary keyword: " + focus_kw if focus_kw else ""}
Live search suggestions (real demand, strongest first): {kw_list}
Competitor pages:
{comp}
Research brief:
{research[:6000]}

Return JSON with keys:
"primary_keyword": best primary keyword (choose from real suggestions when possible),
"secondary_keywords": 5-8 strings,
"lsi_terms": 8-12 related terms,
"search_intent": one of informational/commercial/transactional/navigational,
"angle": one sentence unique angle for {cfg.BRAND},
"h1": the article H1,
"outline": list of {{"h2": str, "points": [str]}} (6-9 sections, include a FAQ section last-but-one and a closing CTA section),
"faqs": 4-6 questions from real search demand,
"title_candidates": 6 meta titles (50-60 characters, primary keyword near the start, end with "| Sehyog Academy" when it fits),
"description_candidates": 6 meta descriptions (145-158 characters, primary keyword, specific benefit, active call to action),
"slug": short lowercase hyphenated slug with the primary keyword"""


_TEXT_KEYS = ("text", "question", "q", "title", "keyword", "term", "value", "name", "description", "h2", "heading", "point")


def _as_text(v):
    """Turn whatever the model returned (string, dict, list, number) into clean text."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, dict):
        for k in _TEXT_KEYS:
            if isinstance(v.get(k), str) and v[k].strip():
                return v[k].strip()
        for x in v.values():
            if isinstance(x, str) and x.strip():
                return x.strip()
        return ""
    if isinstance(v, (list, tuple)):
        return ", ".join(t for t in (_as_text(x) for x in v) if t)
    return str(v).strip()


def _text_list(v):
    if isinstance(v, str):
        v = [x for x in re.split(r"\n|;", v) if x.strip()]
    if isinstance(v, dict):
        v = list(v.values())
    if not isinstance(v, (list, tuple)):
        return []
    out = [_as_text(x) for x in v]
    return list(dict.fromkeys(t for t in out if t))


def _outline(v):
    if isinstance(v, dict):
        v = [{"h2": k, "points": p} for k, p in v.items()]
    if not isinstance(v, (list, tuple)):
        return []
    out = []
    for sec in v:
        if isinstance(sec, dict):
            h2 = _as_text(sec.get("h2") or sec.get("heading") or sec.get("title") or sec.get("section") or "")
            pts = _text_list(sec.get("points") or sec.get("bullets") or sec.get("subpoints") or sec.get("h3") or [])
        else:
            h2, pts = _as_text(sec), []
        if h2:
            out.append({"h2": h2, "points": pts})
    return out


def build_strategy(topic, audience, ctype, words, research, keywords, competitors, focus_kw, api_key=None):
    data = ai.ask_json(strategy_prompt(topic, audience, ctype, words, research, keywords, competitors, focus_kw),
                       system=STRATEGY_SYSTEM, temperature=0.6, api_key=api_key)
    return normalize_strategy(data, topic, focus_kw)


def fast_plan(topic, audience, ctype, words, keywords, focus_kw, api_key=None):
    """FAST MODE: research brief + full SEO strategy + meta options in ONE call. Returns (research_md, strategy)."""
    kw_list = ", ".join(k["keyword"] for k in keywords[:25]) or "none available"
    prompt = f"""Topic: {topic}
Content type: {ctype}; target length about {words} words; audience: {audience}
{"Required primary keyword: " + focus_kw if focus_kw else ""}
Live UK search suggestions (real demand, strongest first): {kw_list}

Return JSON with keys:
"key_facts": 8-12 specific, accurate facts (UK exams, dates, formats, requirements) - only facts you are confident about,
"questions": 6-10 real questions parents and students search for,
"gaps": 4-6 angles most competitor pages miss that {cfg.BRAND} can own,
"primary_keyword", "secondary_keywords" (5-8), "lsi_terms" (8-12), "search_intent", "angle", "h1",
"outline": list of {{"h2": str, "points": [str]}} (6-8 sections, FAQ section last-but-one, closing CTA last),
"faqs": 4-6 questions,
"title_candidates": 4 meta titles (50-60 characters, primary keyword near the start, end with "| Sehyog Academy" when it fits),
"description_candidates": 4 meta descriptions (145-158 characters, primary keyword, specific benefit, active call to action),
"slug": short lowercase hyphenated slug"""
    data = ai.ask_json(prompt, system=STRATEGY_SYSTEM, temperature=0.5, api_key=api_key, lite=True)
    if isinstance(data, list):
        data = next((x for x in data if isinstance(x, dict)), {})
    data = data if isinstance(data, dict) else {}
    md = []
    for key, title in (("key_facts", "Key facts"), ("questions", "Questions people ask"), ("gaps", "Content gaps to win")):
        items = _text_list(data.get(key))
        if items:
            md.append(f"## {title}\n" + "\n".join(f"- {x}" for x in items))
    return "\n\n".join(md), normalize_strategy(data, topic, focus_kw)


def normalize_strategy(data, topic, focus_kw):
    if isinstance(data, list):                      # some models wrap the object in a list
        data = next((x for x in data if isinstance(x, dict)), {})
    if not isinstance(data, dict):
        data = {}
    for k in ("secondary_keywords", "lsi_terms", "faqs", "title_candidates", "description_candidates"):
        data[k] = _text_list(data.get(k))
    data["outline"] = _outline(data.get("outline"))
    for k in ("search_intent", "angle", "h1"):
        data[k] = _as_text(data.get(k))
    data["primary_keyword"] = (focus_kw or _as_text(data.get("primary_keyword")) or topic).strip()
    data["slug"] = re.sub(r"[^a-z0-9-]+", "-", (_as_text(data.get("slug")) or data["primary_keyword"]).lower()).strip("-")[:75]
    return data


# ====================================================================================================
# SEO SCORING, QUALITY & SCHEMA
# ====================================================================================================
POWER = {"guide", "tips", "how", "best", "free", "expert", "step", "complete", "proven", "practical",
         "checklist", "explained", "essential", "ultimate", "plan", "strategy", "mistakes", "what", "why"}
CTA = {"discover", "learn", "book", "get", "find", "start", "try", "download", "see", "explore", "prepare",
       "plan", "boost", "join", "read", "check", "master", "build"}
SPECIFIC = re.compile(r"\d|11\+|gcse|a-level|ks2|ks3|sats|mock|free|expert|uk|grammar|exam", re.I)


def _has(text, kw):
    return kw.lower() in text.lower() if kw else False


def score_title(t, kw):
    n, s, notes = len(t), 0, []
    s += 30 if 50 <= n <= 60 else 18 if 42 <= n <= 65 else 5
    if not 50 <= n <= 60:
        notes.append(f"{n} chars")
    if _has(t, kw):
        s += 25
        if t.lower().find(kw.lower()) <= len(t) * 0.4:
            s += 10
        else:
            notes.append("keyword late")
    else:
        notes.append("no exact keyword")
    s += 10 if re.search(r"sehyog", t, re.I) else 0
    s += 10 if re.search(r"\d", t) else 0
    s += 10 if POWER & set(re.findall(r"[a-z]+", t.lower())) else 0
    s += 5 if not re.search(r"!|[A-Z]{5,}", t) else -10
    return min(100, s), ", ".join(notes) or "strong"


def score_description(d, kw):
    n, s, notes = len(d), 0, []
    s += 30 if 140 <= n <= 158 else 16 if 120 <= n <= 165 else 5
    if not 140 <= n <= 158:
        notes.append(f"{n} chars")
    s += 25 if _has(d, kw) else 0
    if not _has(d, kw):
        notes.append("no exact keyword")
    s += 15 if CTA & set(re.findall(r"[a-z]+", d.lower())) else 0
    s += 15 if SPECIFIC.search(d) else 0
    s += 15 if d.strip().endswith((".", "!", "?")) else 5
    return min(100, s), ", ".join(notes) or "strong"


def fit_title(t):
    """Keep titles within 60 characters without cutting words."""
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= 60:
        return t
    base = re.sub(r"\s*[|–-]\s*Sehyog Academy\s*$", "", t)
    if len(base) + len(" | Sehyog") <= 60:
        return base + " | Sehyog"
    if len(base) <= 60:
        return base
    return base[:60].rsplit(" ", 1)[0].rstrip(":,;-–|")


def fit_desc(d):
    """Keep descriptions within 158 characters, ending cleanly."""
    d = re.sub(r"\s+", " ", d).strip()
    if len(d) <= 158:
        return d
    cut = d[:157]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[:end + 1] if end >= 139 else cut.rsplit(" ", 1)[0].rstrip(",;:") + ".")


def rank_meta(strategy):
    kw = strategy["primary_keyword"]
    strategy["title_candidates"] = [fit_title(t) for t in strategy["title_candidates"] if isinstance(t, str)]
    strategy["description_candidates"] = [fit_desc(d) for d in strategy["description_candidates"] if isinstance(d, str)]
    titles = sorted(({"text": t.strip(), **dict(zip(("score", "notes"), score_title(t.strip(), kw)))}
                     for t in strategy["title_candidates"] if isinstance(t, str) and t.strip()),
                    key=lambda r: -r["score"])
    descs = sorted(({"text": d.strip(), **dict(zip(("score", "notes"), score_description(d.strip(), kw)))}
                    for d in strategy["description_candidates"] if isinstance(d, str) and d.strip()),
                   key=lambda r: -r["score"])
    return titles, descs


# ───────────────────────── article prompt ─────────────────────────
def quick_article_prompt(topic, ctype, words, audience, primary, secondary, questions, pages, notes):
    links = "\n".join(f"- [{p['title']}]({p['url']})" for p in pages[:6])
    return f"""Write the {ctype.lower()} now.
Topic: {topic}
Audience: {audience}
Length: about {words} words
Primary keyword - use this EXACT phrase in the H1, in the first sentence, in one H2, and naturally 3-5 times: "{primary}"
Secondary keywords (each at least once, naturally): {', '.join(secondary)}
Structure: '# ' H1, 6-8 '## ' sections that fully answer the search intent with practical, specific UK guidance,
then '## Frequently asked questions' with 4 '### ' questions (use these where relevant: {'; '.join(questions[:6])}),
then a short closing section inviting readers to {cfg.BRAND} ({cfg.CONTACT}).
Internal links to include naturally (2-4, exact URLs only, no other URLs):
{links}
{('Extra instructions: ' + notes) if notes else ''}
Only state dates or figures you are confident are correct for {cfg.YEAR}/{cfg.YEAR + 1}; otherwise describe them generally."""


def article_system_human(tone):
    """FAST MODE: write the article directly in a natural human voice (no second rewrite pass needed)."""
    return article_system() + f"""
Write it already humanized: voice {ai.TONE_NOTES.get(tone, ai.TONE_NOTES['Warm and authoritative'])}.
Mix short and long sentences, use contractions and plain words, vary paragraph openings, add the practical detail
an experienced tutor would add. Never use: {', '.join(ai.AI_CLICHES)}. No rhetorical openers like "Let's"."""


def article_system():
    return f"""You are the senior content writer for {cfg.BRAND} ({cfg.SITE_URL}). {cfg.ABOUT}
Audience: {cfg.MARKET}. British English. Expert, accurate, genuinely useful, E-E-A-T rich (practical experience,
specific steps, examples a real tutor would give). Never invent statistics, results, testimonials, prices or awards.
Use only facts from the research brief for any dates or figures. Markdown only: one '# ' H1, '## ' H2, '### ' H3,
short paragraphs, '-' lists. No tables, no emojis, no em dashes, no meta lines, no citations in brackets."""


def article_prompt(topic, ctype, words, audience, strategy, research, pages, notes):
    outline = "\n".join(f"## {s.get('h2', '')}\n" + "\n".join(f"- {p}" for p in s.get("points", []))
                        for s in strategy["outline"] if isinstance(s, dict))
    links = "\n".join(f"- [{p['title']}]({p['url']})" for p in pages[:8])
    return f"""Write the {ctype.lower()} now.
Topic: {topic}
Audience: {audience}
Length: about {words} words
H1: {strategy.get('h1') or topic}
Primary keyword (use in H1, first 100 words, one H2, and naturally 3-5 times): {strategy['primary_keyword']}
Secondary keywords (each at least once, naturally): {', '.join(strategy['secondary_keywords'])}
Related terms to weave in: {', '.join(strategy['lsi_terms'])}
Unique angle: {strategy.get('angle', '')}
Outline to follow:
{outline}
FAQ questions to answer under '## Frequently asked questions' as '### ' questions: {'; '.join(strategy['faqs'])}
Internal links to include naturally (2-4, exact URLs only, no other URLs):
{links}
Close with a short section inviting readers to {cfg.BRAND} ({cfg.CONTACT}).
{('Extra instructions: ' + notes) if notes else ''}
Research brief (source of truth for facts):
{research[:7000]}"""


# ───────────────────────── quality gate ─────────────────────────
def extract_faqs(md):
    faqs, in_faq, q, ans = [], False, None, []
    for line in md.splitlines():
        s = line.strip()
        if s.startswith("## "):
            if q:
                faqs.append((q, " ".join(ans).strip())); q, ans = None, []
            in_faq = "question" in s.lower() or "faq" in s.lower()
            continue
        if in_faq and s.startswith("### "):
            if q:
                faqs.append((q, " ".join(ans).strip()))
            q, ans = s[4:].strip(), []
        elif in_faq and q and s:
            ans.append(ai.plain(s))
    if q:
        faqs.append((q, " ".join(ans).strip()))
    return [(q, a) for q, a in faqs if a]


def auto_fix(md, kw, pages):
    """Fix the checks that matter most for ranking: exact keyword in H1, intro and one H2; 2+ internal links."""
    fixes = []
    lines = md.splitlines()
    h1_i = next((i for i, l in enumerate(lines) if l.startswith("# ")), None)
    h2_i = next((i for i, l in enumerate(lines) if l.startswith("## ") and "question" not in l.lower()), None)
    intro_i = next((i for i, l in enumerate(lines) if l.strip() and not l.startswith("#")), None)
    k = kw.lower()
    need_h1 = h1_i is not None and k not in lines[h1_i].lower()
    need_intro = intro_i is not None and k not in " ".join(ai.plain(md).split()[:110]).lower()
    need_h2 = h2_i is not None and not any(l.startswith("## ") and k in l.lower() for l in lines)
    if need_h1 or need_intro or need_h2:
        prompt = ("Rewrite these three pieces so each contains the exact phrase \"" + kw + "\" naturally (British English, "
                  "same meaning, no clickbait). Return JSON {\"h1\": str, \"intro\": str, \"h2\": str}.\n"
                  + json.dumps({"h1": lines[h1_i][2:] if h1_i is not None else "",
                                "intro": lines[intro_i] if intro_i is not None else "",
                                "h2": lines[h2_i][3:] if h2_i is not None else ""}, ensure_ascii=False))
        try:
            data = ai.ask_json(prompt, system=article_system(), temperature=0.4, lite=True)
            data = data if isinstance(data, dict) else {}
            if need_h1 and k in _as_text(data.get("h1")).lower():
                lines[h1_i] = "# " + _as_text(data["h1"]); fixes.append("keyword added to H1")
            if need_intro and k in _as_text(data.get("intro")).lower():
                lines[intro_i] = _as_text(data["intro"]); fixes.append("keyword added to intro")
            if need_h2 and k in _as_text(data.get("h2")).lower():
                lines[h2_i] = "## " + _as_text(data["h2"]); fixes.append("keyword added to an H2")
        except Exception:
            pass
    md = "\n".join(lines)
    host = cfg.SITE_URL.split("//")[-1].replace("www.", "")
    have = {u for u in re.findall(r"\]\((https?://[^)]+)\)", md) if host in u}
    extra = [p for p in pages if p["url"] not in have][: max(0, 3 - len(have))]
    if len(have) < 2 and extra:
        block = "\n".join(f"- [{p['title']}]({p['url']})" for p in extra)
        md = md.rstrip() + f"\n\n## Related guides from {cfg.BRAND}\n{block}\n"
        fixes.append(f"{len(extra)} internal link(s) added")
    return md, fixes


def quality_gate(md, title, desc, kw, secondary, pages, orig=None):
    h1 = re.findall(r"^#\s+(.+)$", md, flags=re.M)
    h2 = re.findall(r"^##\s+(.+)$", md, flags=re.M)
    first100 = " ".join(ai.plain(md).split()[:120])
    links = re.findall(r"\]\((https?://[^)]+)\)", md)
    internal = [l for l in links if cfg.SITE_URL.split("//")[-1].replace("www.", "") in l]
    m = ai.text_metrics(md)
    sec_used = [s for s in secondary if s.lower() in md.lower()]
    checks = [
        ("Single H1", len(h1) == 1, f"{len(h1)} found"),
        ("Primary keyword in H1", bool(h1) and kw.lower() in h1[0].lower(), kw),
        ("Primary keyword in first 100 words", kw.lower() in first100.lower(), ""),
        ("Primary keyword in an H2", any(kw.lower() in h.lower() for h in h2), ""),
        ("Section depth (6+ H2)", len(h2) >= 6, f"{len(h2)} sections"),
        ("Secondary keywords covered", len(sec_used) >= max(1, len(secondary) // 2), f"{len(sec_used)}/{len(secondary)}"),
        ("Meta title 50–60 chars", 50 <= len(title) <= 60, f"{len(title)} chars"),
        ("Meta description 140–158 chars", 140 <= len(desc) <= 158, f"{len(desc)} chars"),
        ("Internal links (2+)", len(internal) >= min(2, len(pages)), f"{len(internal)} links"),
        ("FAQ section", len(extract_faqs(md)) >= 3, f"{len(extract_faqs(md))} answered"),
        ("No AI cliches", m["AI cliches"] == 0, f"{m['AI cliches']} found"),
        ("Readability (Flesch 50+)", m["Readability (Flesch)"] >= 50, str(m["Readability (Flesch)"])),
        ("Sentence variety", m["Sentence variety"] >= 5, str(m["Sentence variety"])),
    ]
    if orig is not None:
        checks.append(("Original wording (no copied passages)", not orig["matches"],
                       f"{orig['score']}/100 vs {orig['checked']} sources"))
    score = round(100 * sum(ok for _, ok, _ in checks) / len(checks))
    return [{"Check": c, "Status": "Pass" if ok else "Review", "Detail": d} for c, ok, d in checks], score


# ───────────────────────── originality (plagiarism vs researched sources) ─────────────────────────
N = 8   # an 8-word identical run is the standard signal of copied text


def _words(t):
    return re.findall(r"[a-z0-9']+", t.lower())


def _shingles(words):
    return {" ".join(words[i:i + N]) for i in range(len(words) - N + 1)}


def originality(md, sources):
    """Compare the article with the full text of every page read during research.
    Returns score (0-100), % of 8-word runs found in a source, and the matching sentences with their source."""
    art_words = _words(ai.plain(md))
    art = _shingles(art_words)
    if not art:
        return {"score": 100, "overlap": 0.0, "matches": [], "checked": 0}
    src_sets = [(s.get("domain") or s.get("url", ""), _shingles(_words(s.get("text", "")))) for s in sources if s.get("text")]
    hit = set()
    for _, sh in src_sets:
        hit |= art & sh
    overlap = round(100 * len(hit) / len(art), 1)
    matches = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", ai.plain(md)):
        ws = _words(sent)
        sh = _shingles(ws)
        for dom, ssh in src_sets:
            if sh & ssh:
                matches.append({"sentence": sent.strip(), "source": dom})
                break
    return {"score": max(0, round(100 - overlap * 4)), "overlap": overlap, "matches": matches[:20],
            "checked": len(src_sets)}


def rewrite_matches(md, matches, tone):
    """Rewrite only the flagged sentences in fresh words (facts kept), then swap them back in."""
    if not matches:
        return md
    sents = [m["sentence"] for m in matches]
    prompt = ("Rewrite each sentence below in completely original wording, keeping the same facts and meaning, "
              "British English, natural human tone. Return JSON: {\"rewrites\": [list of strings in the same order]}.\n"
              + json.dumps(sents, ensure_ascii=False))
    try:
        data = ai.ask_json(prompt, system=ai.humanizer_system(tone), temperature=0.8, lite=True)
        new = data.get("rewrites", []) if isinstance(data, dict) else data
        new = [_as_text(x) for x in new] if isinstance(new, list) else []
    except Exception:
        return md
    out = md
    for old, rep in zip(sents, new):
        if isinstance(rep, str) and rep.strip():
            pat = r"\s+".join(re.escape(w) for w in old.split()[:6])
            m = re.search(pat, out)
            if m:
                end = out.find(old.split()[-1], m.start())
                if end != -1:
                    out = out[:m.start()] + rep.strip() + out[end + len(old.split()[-1]):]
    return out


# ───────────────────────── schema ─────────────────────────
def schema_jsonld(h1, desc, slug, md):
    url = cfg.BLOG_BASE.rstrip("/") + "/" + slug
    today = dt.date.today().isoformat()
    org = {"@type": "EducationalOrganization", "name": cfg.BRAND, "url": cfg.SITE_URL + "/"}
    graph = [{"@type": "Article", "headline": h1[:110], "description": desc, "inLanguage": cfg.LANG,
              "datePublished": today, "dateModified": today, "author": org, "publisher": org,
              "mainEntityOfPage": {"@type": "WebPage", "@id": url}}]
    faqs = extract_faqs(md)
    if faqs:
        graph.append({"@type": "FAQPage", "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]})
    graph.append({"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Home", "item": cfg.SITE_URL + "/"},
        {"@type": "ListItem", "position": 2, "name": "Blog", "item": cfg.BLOG_BASE},
        {"@type": "ListItem", "position": 3, "name": h1[:80], "item": url}]})
    return json.dumps({"@context": "https://schema.org", "@graph": graph}, indent=2, ensure_ascii=False)


# ====================================================================================================
# PANEL 1 · CONTENT STUDIO
# ====================================================================================================
PANEL = {"id": "content", "phase": 1, "title": "Content Studio", "subtitle": "Research to publish-ready article"}
ORDER = ["research", "strategy", "draft", "humanize", "publish"]


class Run:
    """Holds the live UI slots and pushes animation/log updates."""
    def __init__(self, pipe_ph, log_ph, live_ph):
        self.pipe_ph, self.log_ph, self.live_ph = pipe_ph, log_ph, live_ph
        self.states = {k: "idle" for k in ORDER}
        self.lines, self.progress = [], 0
        ai.WAIT_NOTE[0] = self.note

    def note(self, msg):
        """Replace the last 'Google is busy' line instead of adding a new one every second."""
        if self.lines and self.lines[-1][1].startswith("Google is busy"):
            self.lines[-1] = (th.now(), msg)
        else:
            self.lines.append((th.now(), msg))
        self.log_ph.markdown(th.activity(self.lines, True), unsafe_allow_html=True)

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


def _bg(pool, fn, *args):
    """Run fn in a worker thread with the Streamlit session attached (safe access to session_state)."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx, add_script_run_ctx
        ctx = get_script_run_ctx()
    except Exception:
        ctx, add_script_run_ctx = None, None

    def job():
        if ctx is not None:
            import threading
            add_script_run_ctx(threading.current_thread(), ctx)
        return fn(*args)
    return pool.submit(job)


def _pick_primary(topic, keywords, focus_kw):
    if focus_kw:
        return focus_kw
    toks = set(re.findall(r"[a-z0-9+]+", topic.lower()))
    pool_kw = [k for k in keywords[:20] if 2 <= len(k["keyword"].split()) <= 7]
    best = sorted(pool_kw, key=lambda k: (-len(toks & set(re.findall(r"[a-z0-9+]+", k["keyword"]))), -k["signal"],
                                         len(k["keyword"])))
    cand = best[0]["keyword"] if best else ""
    return cand if cand and len(toks & set(cand.split())) >= max(1, len(toks) // 2) else topic.lower().strip()


def _fallback_meta_raw(md, primary):
    h1 = next((l[2:].strip() for l in md.splitlines() if l.startswith("# ")), primary.title())
    t = (h1 if len(h1) <= 42 else h1[:42].rsplit(" ", 1)[0]) + " | Sehyog Academy"
    para = next((ai.plain(l).strip() for l in md.splitlines() if l.strip() and not l.startswith("#")), "")
    d = (para[:150].rsplit(" ", 1)[0] + ".") if para else f"Expert UK guidance on {primary} from {cfg.BRAND}."
    return t, d


def _fallback_meta(md, primary):
    t, d = _fallback_meta_raw(md, primary)
    return seo.fit_title(t), seo.fit_desc(d)


def run_fast(inp, run):
    """FAST MODE: article streams immediately while the SEO plan and competitor pages are prepared in parallel."""
    S = st.session_state
    t0 = time.time()
    pool = cf.ThreadPoolExecutor(max_workers=4)
    run.stage("research", "active", 5)
    run.log(f"Topic received: {inp['topic']} · {'Quick' if inp.get('turbo') else 'Balanced'} mode")
    kw_f = pool.submit(rs.keyword_demand, inp["topic"], inp["focus_kw"])
    pages_f = _bg(pool, rs.cached_site_pages)
    comp_f = pool.submit(rs.competitor_pages_for, inp["topic"] + " UK")
    try:
        keywords = kw_f.result(timeout=4)
    except Exception:
        keywords = []
    try:
        pages = pages_f.result(timeout=4)
    except Exception:
        pages = [{"title": t, "url": u} for t, u in cfg.KNOWN_PAGES]
    primary = _pick_primary(inp["topic"], keywords, inp["focus_kw"])
    secondary = [k["keyword"] for k in keywords if k["keyword"] != primary and len(k["keyword"].split()) <= 6][:5]
    questions = [k["keyword"] for k in keywords if re.match(r"(how|what|when|why|which|is|can|do|does|should)\b", k["keyword"])]
    pages = rs.relevant_pages(pages, inp["topic"] + " " + primary + " " + " ".join(secondary))
    run.log(f"Live search demand: {len(keywords)} UK suggestions · primary keyword: {primary} ({time.time() - t0:.0f}s)")
    run.stage("research", "done", 15)

    # SEO plan (meta options, keyword map, research brief) builds in the background while the article is written
    run.stage("strategy", "active", 20)
    plan_f = _bg(pool, rs.fast_plan, inp["topic"], inp["audience"], inp["ctype"], inp["words"], keywords, primary)
    run.stage("draft", "active")
    run.log("Writing the article now · SEO plan and competitor check running in parallel…")
    t_start_write = time.time()
    try:
        draft = run.stream_into(ai.stream(seo.quick_article_prompt(inp["topic"], inp["ctype"], inp["words"], inp["audience"],
                                                                   primary, secondary, questions, pages, inp["notes"]),
                                          system=seo.article_system_human(inp["tone"]), temperature=0.8,
                                          lite=inp.get("turbo", False)), "Writing article")
    except ai.LLMError as e:
        run.stage("draft", "error"); run.log(str(e), running=False)
        st.error(f"Writing stopped: {e}")
        pool.shutdown(wait=False)
        return
    t_written = time.time()
    run.log(f"Article written: {ai.text_metrics(draft)['Words']} words ({time.time() - t0:.0f}s)")
    run.stage("draft", "done", 70)

    try:
        research, strategy = plan_f.result(timeout=8)
        run.log(f"SEO plan ready ({time.time() - t0:.0f}s)")
    except Exception as e:
        run.log(f"SEO plan unavailable ({str(e)[:80]}); using live search data")
        research, strategy = "", normalize_strategy({}, inp["topic"], primary)
    strategy["primary_keyword"] = primary
    strategy["secondary_keywords"] = secondary or strategy["secondary_keywords"]
    titles, descs = seo.rank_meta(strategy)
    if titles and descs:
        best_t, best_d = titles[0]["text"], descs[0]["text"]
    else:
        best_t, best_d = _fallback_meta(draft, primary)
    run.stage("strategy", "done")
    if S.get("_sx_model"):
        run.log(f"AI model in use: {S['_sx_model']}")

    run.stage("humanize", "active", 80)
    final = ai.rule_based_humanize(draft)
    run.log(f"Human-voice polish: AI phrases {len(ai.cliche_hits(draft))} → {len(ai.cliche_hits(final))}")
    try:
        competitors = comp_f.result(timeout=5)
    except Exception:
        competitors = []
    t_draft = time.time()
    orig = seo.originality(final, competitors)
    if orig["checked"]:
        run.log(f"Originality vs {orig['checked']} pages found via {rs.LAST_SEARCH['engine']}: {orig['score']}/100")
        if orig["matches"]:
            run.log(f"Rewriting {len(orig['matches'])} matching sentence(s)…")
            try:
                final = _bg(pool, seo.rewrite_matches, final, orig["matches"], inp["tone"]).result(timeout=15)
            except Exception:
                run.log("Rewrite skipped (took too long); matching sentences are listed in the report")
            orig = seo.originality(final, competitors)
            run.log(f"Originality after rewrite: {orig['score']}/100")
    else:
        run.log(f"Originality not checked: web search from this server returned no readable pages "
                f"(engine: {rs.LAST_SEARCH['engine']})")
    run.stage("humanize", "done", 92)

    run.stage("publish", "active")
    try:
        final, fixes = _bg(pool, seo.auto_fix, final, primary, pages).result(timeout=12)
    except Exception:
        fixes = []
    pool.shutdown(wait=False)
    if fixes:
        run.log("Auto SEO fixes: " + ", ".join(fixes))
    checks, score = seo.quality_gate(final, best_t, best_d, primary, strategy["secondary_keywords"], pages,
                                     orig if orig["checked"] else None)
    h1 = next((l[2:].strip() for l in final.splitlines() if l.startswith("# ")), strategy.get("h1") or inp["topic"])
    meta = {"meta_title": best_t, "meta_description": best_d, "slug": strategy["slug"]}
    refs = _pick_refs(competitors, [])
    r = {"inp": inp, "research": research, "keywords": keywords, "competitors": competitors, "pages": pages,
         "strategy": strategy, "titles": titles, "descs": descs, "draft": draft, "final": final, "meta": meta,
         "h1": h1, "checks": checks, "score": score, "refs": refs, "orig": orig,
         "m_before": ai.text_metrics(draft), "m_after": ai.text_metrics(final)}
    _rebuild(r)
    run.log(f"Done in {time.time() - t0:.0f}s (writing {t_written - t_start_write:.0f}s · checks {time.time() - t_draft:.0f}s)"
            f" · quality {score}/100 · PDF, meta and schema ready", running=False)
    run.stage("publish", "done", 100)
    run.live_ph.empty()
    S.p1 = r


def run_pipeline(inp, run):
    S = st.session_state
    key = None
    # 1 · RESEARCH ─────────────────────────────────────────────
    run.stage("research", "active", 4)
    run.log(f"Topic received: {inp['topic']}")
    run.log("Researching the topic and collecting live search demand in parallel…")
    kw_pool = cf.ThreadPoolExecutor(max_workers=1)
    kw_future = kw_pool.submit(rs.keyword_demand, inp["topic"], inp["focus_kw"])   # runs while research runs
    try:
        research, sources = rs.grounded_research(inp["topic"], inp["audience"], log=run.log)
    except ai.LLMError as e:
        if "not configured" in str(e) or "rejected" in str(e):
            run.stage("research", "error"); run.log(str(e), running=False)
            st.error(f"Research stopped: {e}")
            return
        run.log(f"Research brief unavailable ({e}); continuing with live search demand")
        research, sources = "", []
    if st.session_state.get("_sx_model"):
        run.log(f"AI model in use: {st.session_state['_sx_model']}")
    run.stage("research", "active", 14)
    try:
        keywords = kw_future.result(timeout=30)
    except Exception:
        keywords = []
    kw_pool.shutdown(wait=False)
    run.log(f"Keyword demand: {len(keywords)} live search suggestions")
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
def _idea_card(idea):
    heat = "".join(f'<i style="display:inline-block;width:5px;height:{6 + j * 2}px;margin-right:2px;border-radius:2px;'
                   f'background:{"#E5604D" if j < idea["heat"] else "#2A3758"}"></i>' for j in range(5))
    kind = idea["type"].split("-")[0].lower()
    badge = {"breaking": "#E5604D", "trending": "#E9A23B"}.get(kind, "#5B7CFA")
    idea = {**idea, "type": {"breaking": "Breaking", "trending": "Trending"}.get(kind, "Evergreen")}
    return (f'<div style="display:flex;gap:10px;align-items:center;margin-bottom:4px">'
            f'<span style="font-size:10.5px;font-weight:700;letter-spacing:.08em;color:{badge};text-transform:uppercase">'
            f'{th.esc(idea["type"])}</span><span style="margin-left:auto">{heat}</span></div>'
            f'<div style="font-weight:600;font-size:14.5px;color:#E7ECF6;margin-bottom:3px">{th.esc(idea["title"])}</div>'
            f'<div style="font-size:12.5px;color:#8C98B3">{th.esc(idea["why_now"])}</div>')


@st.dialog("Trending topic ideas", width="large")
def topics_popup(points):
    S = st.session_state
    if S.get("p1_ideas_for") != points:
        ph = st.empty()
        ph.markdown(th.card('<div style="color:#8C98B3;font-size:13px">Scanning UK news from the last 7 days and live search '
                            f'demand for: <b style="color:#E7ECF6">{th.esc(points)}</b></div>', "Finding hot topics", live=True),
                    unsafe_allow_html=True)
        try:
            S.p1_ideas, S.p1_news = rs.trending_topics(points)
        except Exception as e:
            S.p1_ideas = []
            st.warning(f"Could not fetch topics right now ({str(e)[:80]}).")
        S.p1_ideas_for = points
        ph.empty()
    ideas = S.get("p1_ideas", [])
    if not ideas:
        st.markdown(th.empty_state("No suggestions left", "Close this window or search with different focus points."),
                    unsafe_allow_html=True)
        return
    st.caption("Pick a topic to fill the studio, or remove the ones you don't want.")
    for i, idea in enumerate(list(ideas)):
        c1, c2, c3 = st.columns([8, 2, 1], vertical_alignment="center")
        with c1:
            st.markdown(th.card(_idea_card(idea)), unsafe_allow_html=True)
        with c2:
            if st.button("Use", key=f"p1_use_{i}", type="primary", width="stretch"):
                S["p1_topic"], S["p1_focus"] = idea["title"], idea.get("keyword", "")
                st.rerun()
        with c3:
            if st.button("✕", key=f"p1_x_{i}", help="Remove this suggestion", width="stretch"):
                S.p1_ideas = [x for j, x in enumerate(ideas) if j != i]
                st.rerun(scope="fragment")


def _topic_ideas(engine_ready):
    S = st.session_state
    st.markdown('<div class="sx-label" style="margin:2px 0 6px">Trending topic ideas</div>', unsafe_allow_html=True)
    c1, c2 = st.columns([3, 2], vertical_alignment="bottom")
    pts = c1.text_input("Focus points", key="p1_points", label_visibility="collapsed",
                        placeholder="e.g. 11+ Kent, GCSE maths, A-Level results")
    if c2.button("Find hot topics", width="stretch", disabled=not engine_ready, key="p1_find"):
        S.p1_ideas_for = None                        # always fetch fresh when the button is pressed
        topics_popup(pts)


def render(engine_ready):
    S = st.session_state
    pipe_ph = st.empty()
    done = {k: "done" for k in ORDER} if S.get("p1") else {}
    pipe_ph.markdown(th.pipeline(done, 100 if S.get("p1") else None), unsafe_allow_html=True)

    left, right = st.columns([4, 7], gap="large")
    with left:
        _topic_ideas(engine_ready)
        with st.form("p1_form", border=False):
            topic = st.text_input("Topic", key="p1_topic", placeholder="e.g. 11+ exam preparation timeline for Year 5")
            with st.expander("Options"):
                ctype = st.selectbox("Content type", cfg.CONTENT_TYPES)
                mode = st.radio("Mode", ["Quick · about 30 seconds (recommended)", "Balanced · stronger model, slower",
                                         "Deep · live research + separate humanizer (slowest)"], index=0)
                words = st.select_slider("Length (words)", [600, 800, 1000, 1200, 1500, 1800, 2200], value=1000)
                tone = st.selectbox("Voice", cfg.TONES)
                focus_kw = st.text_input("Focus keyword (optional, otherwise chosen from research)", key="p1_focus")
                audience = st.text_input("Audience", cfg.AUDIENCE_DEFAULT)
                notes = st.text_area("Extra instructions (optional)", height=70)
                seo_page = st.checkbox("Add an SEO details page to the PDF", value=True)
            go = st.form_submit_button("Research & Generate", type="primary", width="stretch", disabled=not engine_ready)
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
                if not rs.is_on_brand(topic):
                    st.warning("This topic isn't directly about Sehyog's services (11+, KS2, KS3, GCSE, A-Level, mock exams, "
                               "tuition). The article will be angled towards UK students and parents so it still supports "
                               "Sehyog's rankings. For the best results, pick a topic from Trending topic ideas.")
                    notes = (notes + " " if notes else "") + ("Connect this topic clearly to UK exam preparation and "
                                                             f"{cfg.BRAND}'s services ({rs.SERVICES}).")
                run = Run(pipe_ph, log_ph, live_ph)
                try:
                    job = run_pipeline if mode.startswith("Deep") else run_fast
                    job({"topic": topic.strip(), "ctype": ctype, "words": words, "tone": tone,
                         "focus_kw": focus_kw.strip(), "audience": audience.strip() or cfg.AUDIENCE_DEFAULT,
                         "notes": notes.strip(), "seo_page": seo_page, "turbo": mode.startswith("Quick")}, run)
                except Exception as e:                      # never show a crash page
                    stage = next((k for k in ORDER if run.states.get(k) == "active"), "publish")
                    run.stage(stage, "error")
                    run.log(f"Stopped: {type(e).__name__}: {str(e)[:160]}", running=False)
                    st.error(f"The run stopped at {stage}. Please click Research & Generate again. "
                             f"Details: {type(e).__name__}: {str(e)[:160]}")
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


# ====================================================================================================
# APP SHELL & NAVIGATION
# ====================================================================================================
# ===== APP UI =====
th.inject()

class _Kit:
    """Shared toolkit handed to separate panel files (they reuse the same engine, theme and PDF)."""
    cfg, ai, th, pdf, rs, seo = cfg, ai, th, pdf, rs, seo


def _load_panel2():
    try:
        import panel2_audit as p2                     # separate file: panel2_audit.py
        return {**p2.PANEL, "render": lambda ready: p2.render(ready, _Kit)}
    except Exception as e:
        return {"id": "audit", "phase": 2, "title": "Site Audit", "subtitle": "Full technical and on-page audit",
                "render": None, "coming": [f"panel2_audit.py could not be loaded: {type(e).__name__}: {str(e)[:120]}",
                                           "Upload panel2_audit.py next to streamlit_app.py and reboot the app"]}


def _load_panel5():
    try:
        import panel5_page as p5                      # separate file: panel5_page.py
        return {**p5.PANEL, "render": lambda ready: p5.render(ready, _Kit)}
    except Exception as e:
        return {"id": "report", "phase": 5, "title": "Page Checker", "subtitle": "On-page SEO check for any page",
                "render": None, "coming": [f"panel5_page.py could not be loaded: {type(e).__name__}: {str(e)[:120]}",
                                           "Upload panel5_page.py next to streamlit_app.py and reboot the app"]}


PANELS = [
    {**PANEL, "render": render},
    _load_panel2(),
    {"id": "indexing", "phase": 3, "title": "Indexing", "subtitle": "New page detection and instant indexing",
     "render": None, "coming": ["Repository and sitemap diff to detect new pages", "Indexed, pending and missed status",
                                "Automatic IndexNow submission and Google Indexing API hook"]},
    {"id": "growth", "phase": 4, "title": "Growth", "subtitle": "Rankings, reviews, social and AI visibility",
     "render": None, "coming": ["Keyword positions with week-on-week change", "UK trending topics and news",
                                "Google Business Profile review replies for approval", "Instagram and Facebook weekly metrics",
                                "AI visibility and digital PR outreach", "Reserved slot for the sub-module on hold"]},
    _load_panel5(),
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
    ("Build", APP_VERSION, "on"),
])
if not engine_ready and engine_reason:
    st.warning(engine_reason)
if current["render"]:
    current["render"](engine_ready)
else:
    th.locked_panel(current["phase"], current["title"], current["coming"])

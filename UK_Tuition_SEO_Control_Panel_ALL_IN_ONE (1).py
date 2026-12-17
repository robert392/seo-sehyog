# =====================================================================
#  UK TUITION SEO CONTROL PANEL — paste this whole file into ONE Colab cell and press Run (Shift+Enter)
#  Then use the tabs: Setup -> any module -> Final Report
# =====================================================================
#@title ⚙️ Cell 1 — Setup & Configuration
# Installs packages, loads keys from Colab Secrets (🔑 icon in the left sidebar),
# defines CONFIG and the shared helpers used by every other cell.

import sys, subprocess
_REQUIRED = ["requests", "beautifulsoup4", "lxml", "pandas", "pytrends", "google-genai",
             "feedparser", "jinja2", "markdown", "ipywidgets"]
subprocess.run([sys.executable, "-m", "pip", "install", "-q", *_REQUIRED], check=False)

import os, re, io, json, time, gzip, uuid, html, getpass, statistics, warnings, traceback
import datetime as dt
from collections import Counter
from urllib.parse import urlparse, urljoin, urldefrag, quote_plus
import requests
import pandas as pd
from bs4 import BeautifulSoup
from IPython.display import display, HTML

warnings.filterwarnings("ignore")
pd.set_option("display.max_colwidth", 120)

try:
    import google.colab  # noqa: F401
    IN_COLAB = True
except ImportError:
    IN_COLAB = False


def get_secret(name, default=""):
    """Colab Secrets → environment variable → default. Never raises."""
    if IN_COLAB:
        try:
            from google.colab import userdata
            val = userdata.get(name)
            if val:
                return str(val).strip()
        except Exception:
            pass
    return str(os.environ.get(name, default)).strip()


# ─────────────────────────── CENTRAL CONFIG ───────────────────────────
CONFIG = {
    # "demo" = sample data everywhere (safe, offline). "live" = real crawling/APIs
    # with automatic fallback to sample data if anything is missing or fails.
    "MODE": "demo",

    "BRAND_NAME": "Sehyog Academy",
    "BRAND_ALIASES": ["Sehyog"],                      # other ways AI engines may write your name
    "SITE_URL": "https://www.your-site.co.uk",         # no trailing slash
    "SITEMAP_URL": "https://www.your-site.co.uk/sitemap.xml",
    "CONTACT_EMAIL": "hello@your-site.co.uk",
    "SERVICE_AREA": "UK (online and in-person)",
    "SPOKESPERSON": "Head of Maths, Sehyog Academy",  # used in PR pitches
    "FREE_RESOURCE_URL": "https://www.your-site.co.uk/free-11-plus-mock-test",

    # Keys (set in Colab Secrets with these exact names)
    "GEMINI_API_KEY": get_secret("GEMINI_API_KEY"),
    "INDEXNOW_KEY": get_secret("INDEXNOW_KEY"),
    "GEMINI_MODEL": "gemini-2.5-flash",                # free-tier model; change if Google renames it
    "GEMINI_MIN_INTERVAL": 7.0,                        # seconds between calls (free tier ≈ 10 req/min)

    # Search Console (optional) — service-account JSON on Drive, account added as a user in GSC
    "GSC_SERVICE_ACCOUNT_JSON": "/content/drive/MyDrive/SEO/gsc-service-account.json",
    "GSC_PROPERTY": "sc-domain:your-site.co.uk",       # or "https://www.your-site.co.uk/"
    "GSC_QUERIES_CSV": "",                             # fallback: GSC → Performance → Export → Queries.csv
    "GSC_COUNTRIES_CSV": "",                           # fallback: Countries.csv from the same export

    "TARGET_KEYWORDS": ["11+ tuition", "GCSE Maths preparation", "11+ mock tests",
                        "GCSE Maths mock tests", "11 plus tutor"],
    # Google Trends treats "+" as OR, so use plain-text variants here (max 5)
    "TRENDS_KEYWORDS": ["11 plus", "11 plus exam", "gcse maths", "gcse maths revision", "mock test"],
    "COMPETITORS": ["Explore Learning", "Atom Learning", "Bond", "Kumon", "Third Space Learning",
                    "MyTutor", "Tutorful", "CGP"],
    "AI_VISIBILITY_QUERIES": [
        "What is the best 11+ tuition in the UK?",
        "Best online 11 plus tutoring for grammar school entry",
        "Where can I find GCSE Maths mock tests for my child?",
        "Best GCSE Maths tuition in the UK",
        "Free 11+ mock tests online UK",
    ],

    # Crawl / rate limits
    "CRAWL_LIMIT": 50,
    "LINK_CHECK_LIMIT": 150,
    "REQUEST_DELAY": 0.8,
    "REQUEST_TIMEOUT": 15,
    "USER_AGENT": "Mozilla/5.0 (compatible; SEO-Audit-Colab/1.0)",

    # Output
    "OUTPUT_DIR": "/content/seo_outputs" if IN_COLAB else "./seo_outputs",
    "SAVE_TO_DRIVE": True,
    "DRIVE_FOLDER": "/content/drive/MyDrive/SEO_Reports",
}

PROMPT_FOR_MISSING_KEYS = False   # True = ask for the Gemini key with a hidden input box
if PROMPT_FOR_MISSING_KEYS and not CONFIG["GEMINI_API_KEY"]:
    CONFIG["GEMINI_API_KEY"] = getpass.getpass("Gemini API key (Enter to skip): ").strip()

IS_LIVE = CONFIG["MODE"].lower() == "live"
AUTO_RUN = False  # False = use the Control Panel (last cell). True = every cell also runs its module straight away
os.makedirs(CONFIG["OUTPUT_DIR"], exist_ok=True)
RESULTS = {"errors": []}   # every module writes its output here; Cell 9 reads it


# ─────────────────────────── SHARED HELPERS ───────────────────────────
def log(msg, level="info"):
    icon = {"info": "ℹ️", "ok": "✅", "warn": "⚠️", "err": "❌"}.get(level, "•")
    print(f"{icon} {msg}")


def safe_run(fn, *args, **kwargs):
    """Run a module without ever crashing the notebook."""
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        log(f"{fn.__name__} failed: {e}", "err")
        RESULTS["errors"].append({"module": fn.__name__, "error": str(e),
                                  "trace": traceback.format_exc()[-800:]})
        return None


def site_host(url=None):
    return urlparse(url or CONFIG["SITE_URL"]).netloc.lower().replace("www.", "")


SESSION = requests.Session()
SESSION.headers.update({"User-Agent": CONFIG["USER_AGENT"], "Accept-Language": "en-GB,en;q=0.9"})


def http_get(url, allow_redirects=True, timeout=None, delay=None, quiet=False, **kw):
    """GET with timeout + polite delay. Returns Response or None."""
    try:
        return SESSION.get(url, allow_redirects=allow_redirects,
                           timeout=timeout or CONFIG["REQUEST_TIMEOUT"], **kw)
    except requests.RequestException as e:
        if not quiet:
            log(f"GET failed {url[:90]} ({e.__class__.__name__})", "warn")
        return None
    finally:
        time.sleep(CONFIG["REQUEST_DELAY"] if delay is None else delay)


def mount_drive():
    """Mount Google Drive once (Colab only). Returns True if available."""
    if not IN_COLAB:
        return False
    if os.path.isdir("/content/drive/MyDrive"):
        return True
    try:
        from google.colab import drive
        drive.mount("/content/drive")
        return True
    except Exception as e:
        log(f"Drive mount skipped: {e}", "warn")
        return False


def save_df(df, name):
    """Save a DataFrame as CSV in OUTPUT_DIR; returns path."""
    path = os.path.join(CONFIG["OUTPUT_DIR"], f"{name}.csv")
    try:
        df.to_csv(path, index=False)
    except Exception as e:
        log(f"Could not save {name}: {e}", "warn")
    return path


def parse_json_loose(text, default=None):
    """Pull JSON out of an LLM reply (handles ``` fences and extra prose)."""
    if not text:
        return default
    t = re.sub(r"```(?:json)?", "", text).strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    for pattern in (r"\{.*\}", r"\[.*\]"):
        m = re.search(pattern, t, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                continue
    return default


_POS = {"great", "excellent", "amazing", "brilliant", "fantastic", "helpful", "recommend", "recommended",
        "best", "love", "loved", "supportive", "patient", "friendly", "improved", "passed", "confident",
        "outstanding", "professional", "clear", "trusted", "reliable", "happy", "pleased", "good", "top"}
_NEG = {"bad", "poor", "terrible", "awful", "rude", "late", "expensive", "disappointed", "disappointing",
        "waste", "worst", "unhelpful", "cancelled", "refund", "complaint", "ignored", "never", "problem",
        "issue", "unprofessional", "overpriced", "confusing", "slow", "avoid", "failed", "lacking"}


def lexicon_sentiment(text):
    """Tiny rule-based sentiment (no downloads). Returns (label, score)."""
    words = re.findall(r"[a-z']+", (text or "").lower())
    score = 0
    for i, w in enumerate(words):
        negated = i > 0 and words[i - 1] in {"not", "no", "never", "isn't", "wasn't", "didn't", "don't"}
        if w in _POS:
            score += -1 if negated else 1
        elif w in _NEG:
            score += 1 if negated else -1
    label = "Positive" if score > 0 else "Negative" if score < 0 else "Neutral"
    return label, score


# ─────────────────────────── GEMINI (free tier) ───────────────────────────
GEMINI_CLIENT, genai_types = None, None
_last_gemini_call = [0.0]


def init_gemini():
    global GEMINI_CLIENT, genai_types
    if not CONFIG["GEMINI_API_KEY"]:
        log("No GEMINI_API_KEY — AI steps will use rule-based fallbacks.", "warn")
        return
    try:
        from google import genai
        from google.genai import types as _types
        GEMINI_CLIENT = genai.Client(api_key=CONFIG["GEMINI_API_KEY"])
        genai_types = _types
        log(f"Gemini ready ({CONFIG['GEMINI_MODEL']})", "ok")
    except Exception as e:
        log(f"Gemini init failed: {e}", "err")


def _grounding_sources(resp):
    out = []
    try:
        gm = resp.candidates[0].grounding_metadata
        for ch in (getattr(gm, "grounding_chunks", None) or []):
            web = getattr(ch, "web", None)
            if web:
                out.append({"title": (web.title or "").strip(), "uri": web.uri or ""})
    except Exception:
        pass
    return out


def ask_gemini(prompt, system=None, grounded=False, temperature=0.6, return_sources=False, max_retries=3):
    """Rate-limited Gemini call. Returns text (or (text, sources)); None on failure/no key."""
    fail = (None, []) if return_sources else None
    if GEMINI_CLIENT is None:
        return fail
    for attempt in range(1, max_retries + 1):
        wait = CONFIG["GEMINI_MIN_INTERVAL"] - (time.time() - _last_gemini_call[0])
        if wait > 0:
            time.sleep(wait)
        try:
            kwargs = {"temperature": temperature}
            if system:
                kwargs["system_instruction"] = system
            if grounded:
                kwargs["tools"] = [genai_types.Tool(google_search=genai_types.GoogleSearch())]
            resp = GEMINI_CLIENT.models.generate_content(
                model=CONFIG["GEMINI_MODEL"], contents=prompt,
                config=genai_types.GenerateContentConfig(**kwargs))
            _last_gemini_call[0] = time.time()
            text = (getattr(resp, "text", None) or "").strip()
            return (text, _grounding_sources(resp)) if return_sources else text
        except Exception as e:
            _last_gemini_call[0] = time.time()
            msg = str(e)
            if any(k in msg for k in ("API key not valid", "PERMISSION_DENIED", "NOT_FOUND", "404")):
                log(f"Gemini: {msg[:160]}", "err")
                return fail
            if grounded and "429" not in msg and ("search" in msg.lower() or "tool" in msg.lower()):
                log("Search grounding unavailable — retrying without it.", "warn")
                grounded = False
                continue
            backoff = 25 * attempt if ("429" in msg or "RESOURCE_EXHAUSTED" in msg) else 4 * attempt
            log(f"Gemini error ({attempt}/{max_retries}): {msg[:140]} → waiting {backoff}s", "warn")
            time.sleep(backoff)
    return fail


init_gemini()
log(f"Mode: {'LIVE' if IS_LIVE else 'DEMO'} | Colab: {IN_COLAB} | Gemini: {GEMINI_CLIENT is not None} | "
    f"IndexNow key: {bool(CONFIG['INDEXNOW_KEY'])}", "ok")


#@title 🩺 Cell 2 — Technical Health & Instant Indexing (IndexNow)
# Crawls sitemap URLs → status codes, redirect chains, meta tags, H1s, broken internal links.

PING_INDEXNOW_AFTER_AUDIT = False   # True = ping IndexNow with every healthy (200) URL after the crawl


def fetch_sitemap_urls(sitemap_url, limit=50, _depth=0):
    """Return up to `limit` page URLs. Handles sitemap indexes and .xml.gz files."""
    r = http_get(sitemap_url)
    if r is None or r.status_code != 200:
        log(f"Sitemap not reachable: {sitemap_url} ({getattr(r, 'status_code', 'no response')})", "warn")
        return []
    content = r.content
    if sitemap_url.endswith(".gz"):
        try:
            content = gzip.decompress(content)
        except Exception:
            pass
    soup = BeautifulSoup(content, "html.parser")   # <image:loc> is ignored, <loc> kept
    locs = [l.get_text(strip=True) for l in soup.find_all("loc")]
    if soup.find("sitemapindex") and _depth < 2:
        urls = []
        for child in locs:
            urls += fetch_sitemap_urls(child, limit - len(urls), _depth + 1)
            if len(urls) >= limit:
                break
        return list(dict.fromkeys(urls))[:limit]
    return list(dict.fromkeys(locs))[:limit]


def audit_page(url):
    row = {"url": url, "status": None, "final_url": url, "redirect_hops": 0, "redirect_chain": "",
           "title": "", "title_len": 0, "meta_description": "", "meta_desc_len": 0, "h1_count": 0,
           "canonical": "", "noindex": False, "response_ms": None, "internal_links": [], "error": ""}
    t0 = time.time()
    r = http_get(url)
    if r is None:
        row["error"] = "Request failed / timeout"
        return row
    row["response_ms"] = int((time.time() - t0 - CONFIG["REQUEST_DELAY"]) * 1000)
    row.update(status=r.status_code, final_url=r.url, redirect_hops=len(r.history))
    if r.history:
        row["redirect_chain"] = " → ".join([h.url for h in r.history] + [r.url])
    if r.status_code == 200 and "html" in r.headers.get("Content-Type", ""):
        soup = BeautifulSoup(r.text, "html.parser")
        row["title"] = soup.title.get_text(strip=True) if soup.title else ""
        md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        row["meta_description"] = (md.get("content") or "").strip() if md else ""
        row["title_len"], row["meta_desc_len"] = len(row["title"]), len(row["meta_description"])
        row["h1_count"] = len(soup.find_all("h1"))
        can = soup.find("link", rel=lambda v: v and "canonical" in v)
        row["canonical"] = can.get("href", "") if can else ""
        robots = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
        row["noindex"] = bool(robots and "noindex" in (robots.get("content") or "").lower())
        links = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("mailto:", "tel:", "javascript:", "#")):
                continue
            absolute = urldefrag(urljoin(r.url, href))[0]
            if site_host(absolute) == site_host():
                links.add(absolute)
        row["internal_links"] = sorted(links)
    return row


def check_link_status(url):
    try:
        r = SESSION.head(url, allow_redirects=True, timeout=CONFIG["REQUEST_TIMEOUT"])
        if r.status_code in (403, 405, 501):
            r = SESSION.get(url, allow_redirects=True, timeout=CONFIG["REQUEST_TIMEOUT"], stream=True)
        return r.status_code
    except requests.RequestException:
        return None
    finally:
        time.sleep(CONFIG["REQUEST_DELAY"] / 2)


def build_issue_table(pages, link_status, link_found_on):
    issues = []

    def add(url, issue, severity, detail, fix):
        issues.append({"url": url, "issue": issue, "severity": severity, "detail": detail, "fix": fix})

    titles = Counter(p["title"] for p in pages if p["title"])
    for p in pages:
        u, s = p["url"], p["status"]
        if p["error"]:
            add(u, "Unreachable", "High", p["error"], "Check server/firewall; remove from sitemap if retired.")
            continue
        if s and s >= 500:
            add(u, f"Server error {s}", "High", "5xx response", "Check server logs / hosting; fix before re-pinging.")
        elif s and s >= 400:
            add(u, f"Client error {s}", "High", "Listed in sitemap but returns an error",
                "Restore the page or 301 it to the closest live page and update the sitemap.")
        if p["redirect_hops"] > 1:
            add(u, f"Redirect chain ({p['redirect_hops']} hops)", "Medium", p["redirect_chain"],
                "Point links and the sitemap straight at the final URL (single 301).")
        elif p["redirect_hops"] == 1:
            add(u, "Redirected URL in sitemap", "Low", p["redirect_chain"], "List the final URL in the sitemap.")
        if s != 200:
            continue
        if not p["title"]:
            add(u, "Missing title", "High", "", "Add a unique 30–60 character title with the main keyword.")
        elif not 30 <= p["title_len"] <= 60:
            add(u, "Title length", "Low", f"{p['title_len']} chars", "Aim for 30–60 characters.")
        elif titles[p["title"]] > 1:
            add(u, "Duplicate title", "Medium", p["title"], "Make each title unique to its page.")
        if not p["meta_description"]:
            add(u, "Missing meta description", "Medium", "", "Write a 120–160 character description with a parent-friendly benefit.")
        elif not 70 <= p["meta_desc_len"] <= 160:
            add(u, "Meta description length", "Low", f"{p['meta_desc_len']} chars", "Aim for 70–160 characters.")
        if p["h1_count"] == 0:
            add(u, "Missing H1", "Medium", "", "Add one H1 that matches the page intent.")
        elif p["h1_count"] > 1:
            add(u, "Multiple H1s", "Low", f"{p['h1_count']} H1 tags", "Keep one H1; demote the others to H2.")
        if p["noindex"]:
            add(u, "noindex page in sitemap", "Medium", "", "Remove from sitemap or drop the noindex tag.")
        if p["response_ms"] and p["response_ms"] > 2500:
            add(u, "Slow response", "Low", f"{p['response_ms']} ms", "Check caching/CDN and server response time.")
    for link, status in link_status.items():
        if status is None or status >= 400:
            for src in link_found_on.get(link, [])[:3]:
                add(src, "Broken internal link", "High", f"→ {link} ({status or 'no response'})",
                    "Update or remove the link, or 301 the target.")
    df = pd.DataFrame(issues, columns=["url", "issue", "severity", "detail", "fix"])
    if not df.empty:
        df["_o"] = df["severity"].map({"High": 0, "Medium": 1, "Low": 2})
        df = df.sort_values(["_o", "issue"]).drop(columns="_o").reset_index(drop=True)
    return df


def _demo_pages():
    b = CONFIG["SITE_URL"]
    def page(path, **kw):
        base = {"url": b + path, "status": 200, "final_url": b + path, "redirect_hops": 0, "redirect_chain": "",
                "title": "11+ Tuition Online | Expert Tutors for Grammar School Entry", "title_len": 57,
                "meta_description": "Small-group 11+ tuition with weekly mock tests and progress reports for parents across the UK.",
                "meta_desc_len": 97, "h1_count": 1, "canonical": b + path, "noindex": False,
                "response_ms": 640, "internal_links": [b + "/", b + "/11-plus-tuition"], "error": ""}
        base.update(kw)
        base["title_len"], base["meta_desc_len"] = len(base["title"]), len(base["meta_description"])
        return base
    return [
        page("/"),
        page("/11-plus-tuition", internal_links=[b + "/11-plus-mock-tests", b + "/old-pricing"]),
        page("/gcse-maths-tuition", title="GCSE Maths", meta_description=""),
        page("/11-plus-mock-tests", h1_count=0, title="11+ Mock Tests Online | Timed GL & CEM Style Papers"),
        page("/blog/11-plus-exam-dates", status=404, title="", meta_description=""),
        page("/gcse-maths-mock-tests", redirect_hops=2, final_url=b + "/gcse/maths-mocks",
             redirect_chain=f"{b}/gcse-maths-mock-tests → {b}/gcse/mocks → {b}/gcse/maths-mocks"),
        page("/about-us", h1_count=2, title="About Us | Qualified UK Tutors and Examiners"),
        page("/contact", response_ms=3100, title="Contact Us | Book a Free 11+ Assessment"),
    ]


def send_indexnow_ping(url_list, key=None, host=None, key_location=None, dry_run=None,
                       endpoint="https://api.indexnow.org/indexnow"):
    """Submit URLs to IndexNow (Bing, Yandex, Seznam, Naver…). Google does not use IndexNow.
    Your key must be hosted at https://<host>/<key>.txt containing only the key."""
    key = key or CONFIG["INDEXNOW_KEY"]
    host = host or urlparse(CONFIG["SITE_URL"]).netloc
    dry_run = (not IS_LIVE) if dry_run is None else dry_run
    urls = [u for u in dict.fromkeys(url_list) if urlparse(u).netloc == host]
    if not urls:
        return {"ok": False, "status": None, "message": f"No URLs on host {host}", "submitted": 0}
    if not key:
        return {"ok": False, "status": None, "submitted": 0,
                "message": f"INDEXNOW_KEY missing. Try key = {uuid.uuid4().hex}, host it at https://{host}/<key>.txt"}
    payload = {"host": host, "key": key, "urlList": urls[:10000],
               "keyLocation": key_location or f"{urlparse(CONFIG['SITE_URL']).scheme}://{host}/{key}.txt"}
    if dry_run:
        log(f"[DRY-RUN] IndexNow would submit {len(payload['urlList'])} URLs", "info")
        return {"ok": True, "status": "DRY-RUN", "message": "Demo mode — nothing sent", "submitted": len(urls)}
    meanings = {200: "OK – URLs submitted", 202: "Accepted – key validation pending",
                400: "Bad request (invalid format)", 403: "Key not valid / key file not found",
                422: "URLs don't belong to host or key mismatch", 429: "Too many requests – slow down"}
    try:
        r = requests.post(endpoint, json=payload, timeout=20,
                          headers={"Content-Type": "application/json; charset=utf-8"})
        res = {"ok": r.status_code in (200, 202), "status": r.status_code,
               "message": meanings.get(r.status_code, r.text[:150]), "submitted": len(urls)}
    except requests.RequestException as e:
        res = {"ok": False, "status": None, "message": f"Request failed: {e}", "submitted": 0}
    log(f"IndexNow → {res['status']} {res['message']}", "ok" if res["ok"] else "warn")
    return res


def verify_indexnow_key_file():
    key = CONFIG["INDEXNOW_KEY"]
    if not key:
        return False
    r = http_get(f"{CONFIG['SITE_URL']}/{key}.txt", quiet=True)
    ok = bool(r is not None and r.status_code == 200 and key in r.text)
    log(f"IndexNow key file {'found' if ok else 'NOT found'} at /{key}.txt", "ok" if ok else "warn")
    return ok


def run_tech_health():
    source = "demo"
    pages, urls = [], []
    if IS_LIVE:
        urls = fetch_sitemap_urls(CONFIG["SITEMAP_URL"], CONFIG["CRAWL_LIMIT"])
        if urls:
            log(f"Crawling {len(urls)} URLs from sitemap…")
            for i, u in enumerate(urls, 1):
                pages.append(audit_page(u))
                if i % 10 == 0:
                    log(f"  {i}/{len(urls)} crawled")
            source = "live"
        else:
            log("Sitemap empty/unreachable → using demo data.", "warn")
    if not pages:
        pages = _demo_pages()
        urls = [p["url"] for p in pages]

    # Broken internal links (links found on pages but not already crawled)
    found_on = {}
    for p in pages:
        for l in p["internal_links"]:
            found_on.setdefault(l, []).append(p["url"])
    crawled = {p["url"]: p["status"] for p in pages} | {p["final_url"]: p["status"] for p in pages}
    link_status = {l: crawled[l] for l in found_on if l in crawled}
    to_check = [l for l in found_on if l not in crawled][: CONFIG["LINK_CHECK_LIMIT"]]
    if source == "live" and to_check:
        log(f"Checking {len(to_check)} extra internal links…")
        for l in to_check:
            link_status[l] = check_link_status(l)
    elif source == "demo":
        link_status.update({l: (404 if "old-pricing" in l else 200) for l in to_check})

    issues = build_issue_table(pages, link_status, found_on)
    pages_df = pd.DataFrame(pages).drop(columns=["internal_links"])
    healthy = [p["final_url"] for p in pages if p["status"] == 200]
    indexnow = {"ok": None, "status": "not run", "message": "Set PING_INDEXNOW_AFTER_AUDIT = True to ping"}
    if PING_INDEXNOW_AFTER_AUDIT:
        if IS_LIVE:
            verify_indexnow_key_file()
        indexnow = send_indexnow_ping(healthy)

    RESULTS["tech"] = {"source": source, "pages_df": pages_df, "issues_df": issues,
                       "sitemap_urls": urls, "indexnow": indexnow}
    save_df(issues, "tech_issues")
    sev = issues["severity"].value_counts().to_dict() if not issues.empty else {}
    log(f"Technical audit ({source}): {len(pages)} pages, {len(issues)} issues {sev}", "ok")
    display(issues if not issues.empty else HTML("<b>No issues found 🎉</b>"))


if AUTO_RUN:
    safe_run(run_tech_health)
# Manual use:  send_indexnow_ping(["https://www.your-site.co.uk/new-page"], dry_run=False)


#@title 📈 Cell 3 — Keyword Rankings, Geo Tracking & Trending Topics
# Priority: GSC API → GSC CSV export → demo data.  Trends: pytrends (GB) + Google News RSS.

def _gsc_service():
    path = CONFIG["GSC_SERVICE_ACCOUNT_JSON"]
    if path.startswith("/content/drive"):
        mount_drive()
    if not os.path.exists(path):
        return None
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    creds = service_account.Credentials.from_service_account_file(
        path, scopes=["https://www.googleapis.com/auth/webmasters.readonly"])
    return build("searchconsole", "v1", credentials=creds, cache_discovery=False)


def gsc_query(svc, dimensions, start, end, row_limit=2500):
    body = {"startDate": str(start), "endDate": str(end), "dimensions": dimensions, "rowLimit": row_limit}
    rows = svc.searchanalytics().query(siteUrl=CONFIG["GSC_PROPERTY"], body=body).execute().get("rows", [])
    return pd.DataFrame([{**{d: r["keys"][i] for i, d in enumerate(dimensions)},
                          "clicks": r["clicks"], "impressions": r["impressions"],
                          "ctr": round(r["ctr"] * 100, 2), "position": round(r["position"], 1)} for r in rows])


def _read_gsc_csv(path, dim):
    if not path:
        return None
    if path.startswith("/content/drive"):
        mount_drive()
    if not os.path.exists(path):
        log(f"CSV not found: {path}", "warn")
        return None
    df = pd.read_csv(path)
    rename = {"Top queries": "query", "Query": "query", "Queries": "query", "Country": "country",
              "Countries": "country", "Clicks": "clicks", "Impressions": "impressions", "CTR": "ctr",
              "Position": "position"}
    df = df.rename(columns={c: rename.get(c, c.lower()) for c in df.columns})
    if "ctr" in df and df["ctr"].dtype == object:
        df["ctr"] = df["ctr"].astype(str).str.rstrip("%").astype(float)
    return df if dim in df.columns else None


def _demo_gsc():
    import random
    rnd = random.Random(42)
    qs = []
    for kw in CONFIG["TARGET_KEYWORDS"]:
        for suffix in ["", " online", " near me", " london", " kent", " birmingham"]:
            pos = round(rnd.uniform(2, 38), 1)
            imp = rnd.randint(40, 2400)
            ctr = max(0.2, round(30 / pos + rnd.uniform(-1, 1), 2))
            qs.append({"query": kw.lower() + suffix, "clicks": int(imp * ctr / 100), "impressions": imp,
                       "ctr": ctr, "position": pos, "prev_position": round(pos + rnd.uniform(-6, 6), 1)})
    queries = pd.DataFrame(qs)
    countries = pd.DataFrame([
        {"country": "gbr", "clicks": 1840, "impressions": 52100, "ctr": 3.53, "position": 14.2},
        {"country": "ind", "clicks": 96, "impressions": 6100, "ctr": 1.57, "position": 22.8},
        {"country": "are", "clicks": 41, "impressions": 1900, "ctr": 2.16, "position": 18.9},
        {"country": "irl", "clicks": 22, "impressions": 900, "ctr": 2.44, "position": 20.4},
        {"country": "usa", "clicks": 15, "impressions": 2300, "ctr": 0.65, "position": 41.0}])
    return queries, countries


def load_rankings():
    end = dt.date.today() - dt.timedelta(days=3)          # GSC data lags ~2-3 days
    start, prev_end = end - dt.timedelta(days=27), end - dt.timedelta(days=28)
    prev_start = prev_end - dt.timedelta(days=27)
    if IS_LIVE:
        try:
            svc = _gsc_service()
            if svc:
                q = gsc_query(svc, ["query"], start, end)
                prev = gsc_query(svc, ["query"], prev_start, prev_end)
                if not q.empty and not prev.empty:
                    q = q.merge(prev[["query", "position"]].rename(columns={"position": "prev_position"}),
                                on="query", how="left")
                c = gsc_query(svc, ["country"], start, end)
                log(f"GSC API: {len(q)} queries, {len(c)} countries", "ok")
                return q, c, "gsc_api"
            log("No GSC service-account file — trying CSV fallback.", "warn")
        except Exception as e:
            log(f"GSC API failed ({str(e)[:120]}) — trying CSV fallback.", "warn")
        q = _read_gsc_csv(CONFIG["GSC_QUERIES_CSV"], "query")
        if q is not None:
            c = _read_gsc_csv(CONFIG["GSC_COUNTRIES_CSV"], "country")
            return q, (c if c is not None else pd.DataFrame()), "gsc_csv"
    q, c = _demo_gsc()
    return q, c, "demo"


def track_keywords(queries):
    rows = []
    for kw in CONFIG["TARGET_KEYWORDS"]:
        variants = {kw.lower(), kw.lower().replace("+", " plus"), kw.lower().replace("+", "")}
        m = queries[queries["query"].str.lower().apply(lambda q: any(v in q for v in variants))]
        if m.empty:
            rows.append({"keyword": kw, "matching_queries": 0, "clicks": 0, "impressions": 0,
                         "avg_position": None, "change": None, "best_query": "—"})
            continue
        w = m["impressions"].clip(lower=1)
        avg = round((m["position"] * w).sum() / w.sum(), 1)
        change = None
        if "prev_position" in m and m["prev_position"].notna().any():
            pm = m.dropna(subset=["prev_position"])
            pw = pm["impressions"].clip(lower=1)
            change = round((pm["prev_position"] * pw).sum() / pw.sum() - avg, 1)   # + = improved
        best = m.sort_values("position").iloc[0]
        rows.append({"keyword": kw, "matching_queries": len(m), "clicks": int(m["clicks"].sum()),
                     "impressions": int(m["impressions"].sum()), "avg_position": avg, "change": change,
                     "best_query": f"{best['query']} (#{best['position']})"})
    return pd.DataFrame(rows)


def fetch_trends():
    """Rising related queries + UK nation/city interest from Google Trends (unofficial, may 429)."""
    kws = CONFIG["TRENDS_KEYWORDS"][:5]
    if not IS_LIVE:
        raise RuntimeError("demo mode")
    from pytrends.request import TrendReq
    pt = TrendReq(hl="en-GB", tz=0, timeout=(10, 25))
    pt.build_payload(kws, geo="GB", timeframe="today 3-m")
    time.sleep(3)
    rising = []
    for kw, d in (pt.related_queries() or {}).items():
        if d and d.get("rising") is not None:
            for _, r in d["rising"].head(8).iterrows():
                rising.append({"seed": kw, "query": r["query"], "growth": r["value"]})
    time.sleep(3)
    regions = pt.interest_by_region(resolution="REGION", inc_low_vol=True).reset_index()
    time.sleep(3)
    try:
        cities = pt.interest_by_region(resolution="CITY", inc_low_vol=True)
        cities = cities.assign(total=cities.sum(axis=1)).sort_values("total", ascending=False).head(15).reset_index()
    except Exception:
        cities = pd.DataFrame()
    return pd.DataFrame(rising), regions, cities


def _demo_trends():
    rising = pd.DataFrame([
        {"seed": "11 plus", "query": "11 plus results day 2026", "growth": "Breakout"},
        {"seed": "11 plus", "query": "11 plus registration deadline kent", "growth": 450},
        {"seed": "11 plus exam", "query": "gl assessment 11 plus practice papers", "growth": 250},
        {"seed": "gcse maths", "query": "gcse maths predicted papers 2026", "growth": 700},
        {"seed": "gcse maths revision", "query": "gcse maths grade boundaries", "growth": 300},
        {"seed": "mock test", "query": "free 11 plus mock test online", "growth": 180}])
    regions = pd.DataFrame({"geoName": ["England", "Northern Ireland", "Wales", "Scotland"],
                            "11 plus": [78, 100, 12, 3], "gcse maths": [100, 64, 82, 5]})
    cities = pd.DataFrame({"geoName": ["Slough", "Sutton", "Maidstone", "Reading", "Birmingham", "Belfast"],
                           "total": [182, 170, 161, 140, 122, 118]})
    return rising, regions, cities


def fetch_news(keywords, per_kw=6):
    import feedparser
    rows = []
    for kw in keywords:
        url = f"https://news.google.com/rss/search?q={quote_plus(kw)}+when:30d&hl=en-GB&gl=GB&ceid=GB:en"
        r = http_get(url, quiet=True)
        if r is None or r.status_code != 200:
            continue
        for e in feedparser.parse(r.content).entries[:per_kw]:
            rows.append({"keyword": kw, "title": e.get("title", ""), "link": e.get("link", ""),
                         "source": (e.get("source") or {}).get("title", ""), "published": e.get("published", "")})
    return pd.DataFrame(rows)


def _demo_news():
    return pd.DataFrame([
        {"keyword": "11 plus", "title": "Grammar school places: what parents need to know this year",
         "link": "https://example.org/a", "source": "Demo Education News", "published": ""},
        {"keyword": "gcse maths", "title": "GCSE maths resits rise as colleges report pressure",
         "link": "https://example.org/b", "source": "Demo Schools Week", "published": ""},
        {"keyword": "mock test", "title": "How mock exams help pupils manage exam nerves",
         "link": "https://example.org/c", "source": "Demo Parenting Blog", "published": ""}])


def generate_topic_ideas(rising, news, n=8):
    seeds = rising["query"].tolist()[:15] if not rising.empty else []
    heads = news["title"].tolist()[:15] if not news.empty else []
    prompt = (f"You plan blog content for a UK tuition website ({CONFIG['BRAND_NAME']}) covering 11+ tuition, "
              f"GCSE Maths preparation and mock tests. Audience: UK parents.\n"
              f"Rising Google Trends queries: {seeds}\nRecent UK news headlines: {heads}\n"
              f"Suggest {n} blog posts. Return ONLY a JSON list of objects with keys: "
              f"title, target_keyword, search_intent, angle (one sentence). Use UK English.")
    ideas = parse_json_loose(ask_gemini(prompt, temperature=0.8), default=None)
    if isinstance(ideas, list) and ideas:
        return pd.DataFrame(ideas), "gemini"
    year = dt.date.today().year
    fallback = [{"title": f"{q.title()}: A Parent's Guide ({year})", "target_keyword": q,
                 "search_intent": "informational", "angle": "Answer the query directly, then link to the relevant service page."}
                for q in (seeds or [k.lower() for k in CONFIG["TARGET_KEYWORDS"]])[:n]]
    return pd.DataFrame(fallback), "template"


def run_rankings():
    queries, countries, src = load_rankings()
    tracking = track_keywords(queries)
    trend_src = "live"
    try:
        rising, regions, cities = fetch_trends()
    except Exception as e:
        if IS_LIVE:
            log(f"Google Trends unavailable ({str(e)[:100]}) — demo trends used.", "warn")
        rising, regions, cities = _demo_trends()
        trend_src = "demo"
    news = fetch_news(CONFIG["TRENDS_KEYWORDS"][:4]) if IS_LIVE else pd.DataFrame()
    if news.empty:
        news = _demo_news()
    ideas, idea_src = generate_topic_ideas(rising, news)

    RESULTS["rank"] = {"source": src, "trends_source": trend_src, "queries": queries, "countries": countries,
                       "tracking": tracking, "rising": rising, "regions": regions, "cities": cities,
                       "news": news, "ideas": ideas, "ideas_source": idea_src}
    for name, df in [("keyword_tracking", tracking), ("gsc_queries", queries), ("rising_queries", rising),
                     ("topic_ideas", ideas)]:
        save_df(df, name)
    log(f"Rankings source: {src} | Trends: {trend_src} | News items: {len(news)} | Ideas: {idea_src}", "ok")
    print("\n📌 Target keyword tracking (change: + = moved up)"); display(tracking)
    print("\n🌍 Country performance (GSC)"); display(countries.head(10))
    print("\n🗺️ UK nation interest (Trends)"); display(regions)
    print("\n🔥 Rising queries"); display(rising.head(12))
    print("\n✍️ Blog topic ideas"); display(ideas)


if AUTO_RUN:
    safe_run(run_rankings)


#@title 🤖 Cell 4 — AI Visibility & GEO (Generative Engine) Monitoring
# Asks Gemini (with Google Search grounding when available) the questions parents ask,
# then scores brand mentions, ranking, citations and sentiment vs competitors.

AI_QUERY_LIMIT = 5            # each query = 1 Gemini call (free-tier friendly)
USE_PUBLIC_SNIPPETS = False   # True = also read DuckDuckGo HTML result snippets (unofficial, best-effort)

# ✍️ Paste answers from ChatGPT / Perplexity / Google AI Overviews here (any number):
MANUAL_AI_RESPONSES = [
    # {"engine": "ChatGPT", "query": "best 11+ tuition in Kent",
    #  "response": """paste the full answer here, including any links it shows"""},
]

PARENT_PROMPT = ("I'm a parent in the UK. {q}\nPlease recommend specific tuition providers, platforms or "
                 "websites by name, explain briefly why, and include their website links.")


def _first_pos(text_lower, names):
    hits = [m.start() for n in names if n
            for m in [re.search(r"(?<![a-z])" + re.escape(n.lower()) + r"(?![a-z])", text_lower)] if m]
    return min(hits) if hits else None


def analyse_ai_answer(engine, query, text, sources=None):
    """Brand/competitor mentions, rank, citations, sentiment and a 0–100 visibility score."""
    text = text or ""
    low = text.lower()
    brand_names = [CONFIG["BRAND_NAME"]] + CONFIG["BRAND_ALIASES"]
    brand_pos = _first_pos(low, brand_names)
    comp_pos = {c: _first_pos(low, [c]) for c in CONFIG["COMPETITORS"]}
    ordered = sorted([(n, p) for n, p in [(CONFIG["BRAND_NAME"], brand_pos)] + list(comp_pos.items())
                      if p is not None], key=lambda x: x[1])
    rank = next((i + 1 for i, (n, _) in enumerate(ordered) if n == CONFIG["BRAND_NAME"]), None)

    urls = re.findall(r"https?://[^\s)\]>\"'<]+", text)
    cited = {site_host(u) for u in urls}
    cited |= {(s.get("title") or "").lower().replace("www.", "") for s in (sources or [])}
    brand_cited = any(site_host() in d for d in cited if d)

    sentiment = "—"
    if brand_pos is not None:
        sents = [s for s in re.split(r"(?<=[.!?])\s+", text) if any(b.lower() in s.lower() for b in brand_names)]
        sentiment = lexicon_sentiment(" ".join(sents))[0]

    flags = []
    if brand_pos is None and any(p is not None for p in comp_pos.values()):
        flags.append("Competitors named, brand absent")
    if brand_pos is not None and not brand_cited:
        flags.append("Brand mentioned but site not cited")
    if brand_pos is None and not any(p is not None for p in comp_pos.values()):
        flags.append("No providers named")

    score = (50 if brand_pos is not None else 0) + (25 if rank and rank <= 3 else 0) + (25 if brand_cited else 0)
    row = {"engine": engine, "query": query, "brand_mentioned": brand_pos is not None, "brand_rank": rank,
           "brand_cited": brand_cited, "sentiment": sentiment, "competitors_named": len([1 for p in comp_pos.values() if p is not None]),
           "visibility_score": score, "flags": "; ".join(flags) or "OK",
           "cited_domains": ", ".join(sorted(d for d in cited if d))[:200]}
    row.update({f"m:{c}": comp_pos[c] is not None for c in CONFIG["COMPETITORS"]})
    row[f"m:{CONFIG['BRAND_NAME']}"] = brand_pos is not None
    return row


def add_manual_response(engine, query, response_text):
    """Helper: add a pasted ChatGPT/Perplexity/AI Overview answer and show its analysis."""
    MANUAL_AI_RESPONSES.append({"engine": engine, "query": query, "response": response_text})
    res = analyse_ai_answer(engine, query, response_text)
    display(pd.DataFrame([res])[["engine", "query", "brand_mentioned", "brand_rank", "brand_cited",
                                 "sentiment", "visibility_score", "flags"]])
    return res


def fetch_search_snippets(query, n=8):
    """Optional: public DuckDuckGo HTML snippets (no key). Best-effort; may be blocked."""
    r = http_get("https://html.duckduckgo.com/html/?q=" + quote_plus(query + " UK"), quiet=True)
    if r is None or r.status_code != 200:
        return ""
    soup = BeautifulSoup(r.text, "html.parser")
    parts = []
    for res in soup.select(".result")[:n]:
        a, snip = res.select_one(".result__a"), res.select_one(".result__snippet")
        if a:
            parts.append(f"{a.get_text(' ', strip=True)} {a.get('href', '')} {snip.get_text(' ', strip=True) if snip else ''}")
    return "\n".join(parts)


DEMO_AI_ANSWERS = [
    ("Gemini (demo)", "What is the best 11+ tuition in the UK?",
     "Popular options include Atom Learning for adaptive online practice, Explore Learning centres for in-person "
     "support, and Bond books for self-study. Sehyog Academy is also a good choice for small-group live 11+ "
     "classes with mock tests. See https://www.atomlearning.com and https://www.explorelearning.co.uk."),
    ("Gemini (demo)", "Where can I find GCSE Maths mock tests for my child?",
     "Try Third Space Learning, CGP practice papers, and MyTutor for one-to-one help. Exam boards also publish "
     "past papers. https://thirdspacelearning.com"),
    ("Perplexity (pasted demo)", "Best online 11 plus tutoring for grammar school entry",
     "1. Sehyog Academy – excellent, structured weekly mocks and clear progress reports (https://www.your-site.co.uk). "
     "2. Atom Learning. 3. Tutorful for finding private tutors."),
]


def run_ai_visibility():
    rows, src = [], "demo"
    if GEMINI_CLIENT is not None and IS_LIVE:
        src = "live"
        for q in CONFIG["AI_VISIBILITY_QUERIES"][:AI_QUERY_LIMIT]:
            log(f"Asking Gemini: {q}")
            prompt = PARENT_PROMPT.format(q=q)
            if USE_PUBLIC_SNIPPETS:
                snips = fetch_search_snippets(q)
                if snips:
                    prompt += "\n\nPublic search snippets for context:\n" + snips[:3000]
            text, sources = ask_gemini(prompt, grounded=True, temperature=0.3, return_sources=True)
            if text:
                rows.append(analyse_ai_answer("Gemini (grounded)", q, text, sources))
    if not rows:
        if IS_LIVE:
            log("Gemini unavailable — showing demo answers. Add GEMINI_API_KEY for live checks.", "warn")
        rows = [analyse_ai_answer(e, q, t) for e, q, t in DEMO_AI_ANSWERS]
    for m in MANUAL_AI_RESPONSES:
        rows.append(analyse_ai_answer(m.get("engine", "Manual"), m.get("query", ""), m.get("response", "")))

    df = pd.DataFrame(rows)
    mcols = [c for c in df.columns if c.startswith("m:")]
    matrix = df[["engine", "query"] + mcols].copy()
    matrix[mcols] = matrix[mcols].fillna(False).astype(bool).replace({True: "✓", False: "–"})
    matrix.columns = [c[2:] if c.startswith("m:") else c for c in matrix.columns]
    share = (df[mcols].fillna(False).astype(bool).mean() * 100).round(0).sort_values(ascending=False)
    share.index = [i[2:] for i in share.index]
    overall = round(df["visibility_score"].mean(), 1) if len(df) else 0.0

    summary = df[["engine", "query", "brand_mentioned", "brand_rank", "brand_cited", "sentiment",
                  "visibility_score", "flags"]]
    RESULTS["ai"] = {"source": src, "summary": summary, "matrix": matrix, "share_of_voice": share.to_frame("mention_%"),
                     "score": overall}
    save_df(summary, "ai_visibility"); save_df(matrix, "ai_competitor_matrix")
    log(f"AI visibility score: {overall}/100 across {len(df)} answers ({src})", "ok")
    display(summary); print("\n🏁 Competitor mention matrix"); display(matrix)
    print("\n📊 Share of voice (% of answers mentioning)"); display(share.to_frame("mention_%"))


if AUTO_RUN:
    safe_run(run_ai_visibility)
# Example: add_manual_response("ChatGPT", "best 11+ tuition in Kent", """...pasted answer...""")


#@title ✅ Cell 5 — Pre-Publish Content & Schema QA Gate (Human Sign-Off)
# Provide ONE input: a draft URL, raw HTML, or plain text/markdown. Empty = demo draft.

DRAFT_URL = ""        # e.g. "https://staging.your-site.co.uk/blog/11-plus-guide"
DRAFT_HTML = """"""   # paste full page HTML
DRAFT_TEXT = """"""   # or paste plain text / markdown (schema + meta checks will flag as missing)
FOCUS_KEYWORD = "11+ tuition"
EXPECTED_SCHEMAS = ["Course", "FAQPage", "LocalBusiness"]

HUMAN_APPROVAL = False   # 🔒 MANDATORY: a human editor must set this to True after reviewing
APPROVER_NAME = ""

SCHEMA_RULES = {
    "Course": {"types": {"Course"}, "required": ["name", "description", "provider"],
               "recommended": ["offers", "hasCourseInstance"]},
    "FAQPage": {"types": {"FAQPage"}, "required": ["mainEntity"], "recommended": []},
    "LocalBusiness": {"types": {"LocalBusiness", "ProfessionalService", "EducationalOrganization"},
                      "required": ["name", "address", "telephone", "url"],
                      "recommended": ["openingHoursSpecification", "geo", "areaServed", "aggregateRating"]},
}

DEMO_DRAFT_HTML = """<html><head>
<title>11+ Tuition Online for Grammar School Entry in 2026 | Expert UK Tutors and Weekly Mock Tests</title>
<meta name="description" content="11+ tuition that works.">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Course","name":"11+ Maths & English Course",
 "description":"Weekly live 11+ classes with timed mock tests."}</script>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"FAQPage","mainEntity":[
 {"@type":"Question","name":"When should my child start 11+ preparation?",
  "acceptedAnswer":{"@type":"Answer","text":"Most families start in Year 4 or early Year 5."}},
 {"@type":"Question","name":"Do you offer mock tests?"}]}</script>
</head><body>
<h1>11+ Tuition That Builds Confidence</h1>
<p>In today's fast-paced world, it is crucial to delve into 11+ preparation early. Our tutors help your child.</p>
<h3>Why parents choose us</h3><p>Small groups, weekly feedback and GL-style papers.</p>
<h2>How our 11+ mock tests work</h2><p>Timed papers every fortnight with a parent report.</p>
<img src="mock.png"><a href="/11-plus-tuition">our 11+ course</a>
</body></html>"""


def load_draft():
    if DRAFT_URL.strip():
        r = http_get(DRAFT_URL.strip())
        if r is not None and r.status_code == 200:
            return r.text, f"url:{DRAFT_URL}"
        log("Draft URL not reachable — falling back to pasted/demo content.", "warn")
    if DRAFT_HTML.strip():
        return DRAFT_HTML, "html"
    if DRAFT_TEXT.strip():
        import markdown as md
        return f"<html><body>{md.markdown(DRAFT_TEXT)}</body></html>", "text"
    return DEMO_DRAFT_HTML, "demo"


def extract_jsonld(soup):
    nodes, errors = [], []
    for s in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        try:
            data = json.loads(s.string or s.get_text())
        except Exception as e:
            errors.append(f"Invalid JSON-LD: {str(e)[:80]}")
            continue
        stack = [data]
        while stack:
            n = stack.pop()
            if isinstance(n, list):
                stack.extend(n)
            elif isinstance(n, dict):
                if "@graph" in n:
                    stack.extend(n["@graph"] if isinstance(n["@graph"], list) else [n["@graph"]])
                if n.get("@type"):
                    nodes.append(n)
    return nodes, errors


def _types(node):
    t = node.get("@type")
    return set(t) if isinstance(t, list) else {t}


def check_schema(nodes):
    rows = []
    for name in EXPECTED_SCHEMAS:
        rule = SCHEMA_RULES[name]
        found = [n for n in nodes if _types(n) & rule["types"]]
        if not found:
            rows.append((f"Schema: {name}", "NEEDS FIX", "Not found",
                         f"Add {name} JSON-LD (validate at validator.schema.org / Rich Results Test)."))
            continue
        node = found[0]
        missing = [f for f in rule["required"] if not node.get(f)]
        rec_missing = [f for f in rule["recommended"] if not node.get(f)]
        if name == "FAQPage" and node.get("mainEntity"):
            qs = node["mainEntity"] if isinstance(node["mainEntity"], list) else [node["mainEntity"]]
            bad = [i + 1 for i, q in enumerate(qs) if not (isinstance(q, dict) and q.get("name")
                   and isinstance(q.get("acceptedAnswer"), dict) and q["acceptedAnswer"].get("text"))]
            if bad:
                missing.append(f"acceptedAnswer.text on Q{bad}")
        if missing:
            rows.append((f"Schema: {name}", "NEEDS FIX", f"Missing: {', '.join(missing)}",
                         f"Add the missing {name} properties: {', '.join(missing)}."))
        else:
            note = f"Recommended to add: {', '.join(rec_missing)}" if rec_missing else "All basic fields present"
            if name == "FAQPage":
                note += " (FAQ rich results are now limited by Google, but the markup still helps AI answers)"
            rows.append((f"Schema: {name}", "PASS", note, "—"))
    return rows


def suggest_internal_links(soup, text):
    sitemap = RESULTS.get("tech", {}).get("sitemap_urls") or [p["url"] for p in _demo_pages()]
    linked = {urldefrag(urljoin(CONFIG["SITE_URL"] + "/", a["href"]))[0].rstrip("/")
              for a in soup.find_all("a", href=True)}
    stop = {"the", "and", "for", "with", "your", "our", "how", "what", "a", "to", "of", "in", "uk", "blog", "www", "com", "co", "html"}
    tokens = set(re.findall(r"[a-z0-9]+", (FOCUS_KEYWORD + " " + text[:4000]).lower().replace("+", " plus "))) - stop
    tokens |= {"11"} if "11" in FOCUS_KEYWORD else set()
    scored = []
    for u in sitemap:
        path_tokens = set(re.findall(r"[a-z0-9]+", urlparse(u).path.lower())) - stop
        overlap = path_tokens & tokens
        if overlap and u.rstrip("/") not in linked:
            scored.append((len(overlap), u))
    return [u for _, u in sorted(scored, reverse=True)[:5]], len([l for l in linked if site_host(l) == site_host()])


def eeat_audit(text):
    prompt = (f"Audit this UK education page draft for Google E-E-A-T (parents choosing 11+/GCSE tuition).\n"
              f"Return ONLY JSON: {{\"experience\":0-10,\"expertise\":0-10,\"authoritativeness\":0-10,"
              f"\"trust\":0-10,\"strengths\":[..],\"fixes\":[\"specific, actionable fix\", ...]}}\n\nDRAFT:\n{text[:6000]}")
    data = parse_json_loose(ask_gemini(prompt, temperature=0.2), default=None)
    if isinstance(data, dict) and "fixes" in data:
        data["source"] = "gemini"
        return data
    low = text.lower()
    checks = {
        "author byline": bool(re.search(r"\b(written by|author|reviewed by)\b", low)),
        "credentials (QTS, examiner, degree, years)": bool(re.search(r"\b(qts|qualified teacher|examiner|pgce|years of experience|\d+\+? years)\b", low)),
        "real results / case examples": bool(re.search(r"\b(our students|last year|results|passed|offers? from)\b", low)),
        "contact / location details": bool(re.search(r"(@|\bphone\b|\bcall\b|\baddress\b|\bcontact\b)", low)),
        "dated / updated info": bool(re.search(r"\b(updated|20\d\d)\b", low)),
        "sources / exam board references": bool(re.search(r"\b(gl assessment|cem|aqa|edexcel|ocr|ofqual|gov\.uk)\b", low)),
    }
    present = sum(checks.values())
    return {"experience": present, "expertise": present, "authoritativeness": present, "trust": present,
            "strengths": [k for k, v in checks.items() if v],
            "fixes": [f"Add {k}." for k, v in checks.items() if not v], "source": "heuristic"}


def run_qa_gate():
    raw, src = load_draft()
    soup = BeautifulSoup(raw, "html.parser")
    text = soup.get_text(" ", strip=True)
    rows = []

    nodes, errs = extract_jsonld(soup)
    rows += [("JSON-LD syntax", "NEEDS FIX", e, "Fix the JSON syntax (trailing commas, quotes).") for e in errs]
    rows += check_schema(nodes)

    title = soup.title.get_text(strip=True) if soup.title else ""
    rows.append(("Meta title", "PASS" if 30 <= len(title) <= 60 else "NEEDS FIX", f"{len(title)} chars: {title[:70]}",
                 "—" if 30 <= len(title) <= 60 else "Rewrite to 30–60 chars, keyword near the start, brand at the end."))
    if title and FOCUS_KEYWORD.lower() not in title.lower():
        rows.append(("Focus keyword in title", "NEEDS FIX", f"'{FOCUS_KEYWORD}' not in title", "Include the focus keyword in the title."))
    md_tag = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    desc = (md_tag.get("content") or "").strip() if md_tag else ""
    ok = 70 <= len(desc) <= 160
    rows.append(("Meta description", "PASS" if ok else "NEEDS FIX", f"{len(desc)} chars",
                 "—" if ok else "Write 120–160 chars: who it's for, the benefit, and a call to action."))

    h1s, h2s = soup.find_all("h1"), soup.find_all("h2")
    rows.append(("Single H1", "PASS" if len(h1s) == 1 else "NEEDS FIX", f"{len(h1s)} H1 found",
                 "—" if len(h1s) == 1 else "Use exactly one H1 containing the focus keyword."))
    rows.append(("H2 structure", "PASS" if len(h2s) >= 2 else "NEEDS FIX", f"{len(h2s)} H2 found",
                 "—" if len(h2s) >= 2 else "Break the content into at least 2–3 H2 sections parents can scan."))
    levels = [int(h.name[1]) for h in soup.find_all(re.compile("^h[1-6]$"))]
    skips = [f"H{a}→H{b}" for a, b in zip(levels, levels[1:]) if b - a > 1]
    rows.append(("Heading order", "PASS" if not skips else "NEEDS FIX", ", ".join(skips) or "No skipped levels",
                 "—" if not skips else "Don't skip levels (e.g. H1→H3); use H2 first."))
    words = len(text.split())
    rows.append(("Word count", "PASS" if words >= 600 else "NEEDS FIX", f"{words} words",
                 "—" if words >= 600 else "Expand to 600+ words with genuinely useful parent guidance."))
    no_alt = [i.get("src", "?") for i in soup.find_all("img") if not (i.get("alt") or "").strip()]
    rows.append(("Image alt text", "PASS" if not no_alt else "NEEDS FIX", f"{len(no_alt)} missing",
                 "—" if not no_alt else f"Add descriptive alt text to: {', '.join(no_alt[:5])}"))

    suggestions, n_internal = suggest_internal_links(soup, text)
    ok = n_internal >= 3
    rows.append(("Internal links", "PASS" if ok else "NEEDS FIX", f"{n_internal} internal links",
                 "—" if ok else "Add 3+ contextual internal links. Suggested: " + ", ".join(suggestions or ["(crawl sitemap in Cell 2)"])))

    eeat = eeat_audit(text)
    avg = round(sum(eeat.get(k, 0) for k in ["experience", "expertise", "authoritativeness", "trust"]) / 4, 1)
    rows.append((f"E-E-A-T ({eeat['source']})", "PASS" if avg >= 7 else "NEEDS FIX", f"Average {avg}/10",
                 "—" if avg >= 7 else " | ".join(eeat.get("fixes", [])[:5])))

    df = pd.DataFrame(rows, columns=["check", "status", "detail", "recommended_fix"])
    n_fix = int((df["status"] == "NEEDS FIX").sum())
    if not HUMAN_APPROVAL:
        gate = "BLOCKED – awaiting human sign-off"
    elif n_fix:
        gate = f"APPROVED BY {APPROVER_NAME or 'HUMAN'} WITH {n_fix} OPEN ISSUES"
    else:
        gate = f"READY TO PUBLISH – approved by {APPROVER_NAME or 'human reviewer'}"
    RESULTS["qa"] = {"source": src, "checklist": df, "needs_fix": n_fix, "gate": gate,
                     "human_approval": HUMAN_APPROVAL, "eeat": eeat}
    save_df(df, "prepublish_checklist")
    log(f"QA gate: {len(df) - n_fix} PASS / {n_fix} NEEDS FIX → {gate}", "ok" if "READY" in gate else "warn")

    def color(v):
        return "background-color:#d1fae5" if v == "PASS" else "background-color:#fee2e2"
    try:
        display(df.style.map(color, subset=["status"]))
    except Exception:
        display(df)


if AUTO_RUN:
    safe_run(run_qa_gate)


#@title ✍️ Cell 6 — AI Content Humanizer (Anti-AI Tone Converter)
# Paste any AI-generated draft below. Returns Before/After + readability metrics.

HUMANIZE_INPUT = """In today's fast-paced world, preparing for the 11+ exam is crucial for your child's future. \
Let's delve into the key strategies that can help unlock their full potential. Furthermore, it is important to note \
that a holistic approach is paramount. Moreover, leveraging mock tests can be a game-changer in navigating the \
complexities of grammar school admissions. In conclusion, embarking on this journey early will empower your child \
to elevate their performance and foster a love of learning."""

AI_CLICHES = ["in today's fast-paced world", "in today's digital age", "it is important to note", "it's important to note",
              "it is worth noting", "in conclusion", "navigating the complexities", "navigate the complexities",
              "unlock their full potential", "unlock your", "game-changer", "game changer", "delve", "delving",
              "crucial", "furthermore", "moreover", "holistic", "paramount", "leverage", "leveraging", "embark",
              "embarking", "journey", "tapestry", "realm", "landscape", "elevate", "empower", "foster", "pivotal",
              "seamless", "robust", "ever-evolving", "testament", "dive into", "look no further", "cutting-edge",
              "plethora", "myriad", "harness", "unleash", "vital", "comprehensive guide", "in the realm of"]

US_TO_UK = {r"\bmath\b": "maths", r"\bcolor": "colour", r"\bfavorite": "favourite", r"\bcenter\b": "centre",
            r"\borganiz": "organis", r"\brealiz": "realis", r"\bpracticing\b": "practising", r"\bmom\b": "mum",
            r"\bmoms\b": "mums", r"\benrollment\b": "enrolment", r"\bprogram\b": "programme"}

def humanizer_system():
    return f"""You are a senior UK copy editor for {CONFIG['BRAND_NAME']}, a tuition provider (11+, GCSE Maths, mock tests).
Rewrite the draft so it reads like an experienced, warm UK tutor talking to parents.
Rules:
- British English spelling and terms (maths, Year 5, mum, programme, revision).
- Mix short punchy sentences with longer ones. Use contractions. Plain words.
- Never use: {', '.join(AI_CLICHES)}.
- No em dashes, no "Let's", no rhetorical openers, no bullet-point dumps unless the original had lists.
- Keep every fact, claim and keyword from the original; do not invent statistics, results or credentials.
- Keep roughly the same length. Return ONLY the rewritten text."""


def text_metrics(text):
    sents = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    lens = [len(s.split()) for s in sents] or [0]
    low = text.lower()
    hits = {c: low.count(c) for c in AI_CLICHES if c in low}
    us = sum(len(re.findall(p, low)) for p in US_TO_UK)
    return {"words": len(text.split()), "sentences": len(sents), "avg_sentence_len": round(statistics.mean(lens), 1),
            "sentence_len_variation": round(statistics.pstdev(lens), 1), "ai_cliches": sum(hits.values()),
            "cliches_found": ", ".join(hits) or "—", "us_spellings": us, "em_dashes": text.count("—")}


_RULE_REPLACEMENTS = [
    (r"in today'?s (fast-paced|digital) (world|age),?\s*", ""), (r"it(?: is|'s) (important|worth) (to note|noting) that\s*", ""),
    (r"\bin conclusion,?\s*", ""), (r"\bfurthermore,?\s*", "Also, "), (r"\bmoreover,?\s*", "On top of that, "),
    (r"\b(help )?unlock(ing)? (their|your) full potential\b", "help them do their best"),
    (r"\ba holistic\b", "an all-round"), (r"\blet'?s delve into\b", "Here are"),
    (r"\bdelve into\b", "look at"), (r"\bdelving into\b", "looking at"), (r"\bcrucial\b", "important"),
    (r"\bparamount\b", "essential"), (r"\bholistic\b", "all-round"), (r"\bleverag(e|ing)\b", "us\\1"),
    (r"\bgame[- ]changer\b", "big help"), (r"\bnavigating the complexities of\b", "getting through"),
    (r"\bembark(ing)? on this journey\b", "start\\1"),
    (r"\bempower\b", "help"), (r"\belevate\b", "lift"), (r"\bfoster\b", "build"), (r"\bpivotal\b", "key"),
    (r"\bseamless(ly)?\b", "smooth\\1"), (r"\brobust\b", "solid"), (r"\bvital\b", "important"), (r"—", ", ")]


def rule_based_humanize(text):
    out = text
    for pat, rep in _RULE_REPLACEMENTS:
        out = re.sub(pat, rep, out, flags=re.I)
    for pat, rep in US_TO_UK.items():
        out = re.sub(pat, rep, out, flags=re.I)
    out = re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)  # re-capitalise
    return re.sub(r"\s{2,}", " ", out).strip()


def humanize(text):
    after = ask_gemini(f"DRAFT:\n{text}", system=humanizer_system(), temperature=0.9)
    method = "gemini"
    if after:
        left = text_metrics(after)
        if left["ai_cliches"]:     # one clean-up pass if any banned words slipped through
            fixed = ask_gemini(f"Remove these words/phrases naturally ({left['cliches_found']}) and return only the text:\n{after}",
                               system=humanizer_system(), temperature=0.5)
            after = fixed or after
    else:
        after, method = rule_based_humanize(text), "rule-based (add GEMINI_API_KEY for a full rewrite)"
    return after, method


def run_humanizer(text=None):
    before = (text or HUMANIZE_INPUT).strip()
    after, method = humanize(before)
    mb, ma = text_metrics(before), text_metrics(after)
    metrics = pd.DataFrame([mb, ma], index=["Before", "After"]).T
    RESULTS["humanizer"] = {"before": before, "after": after, "method": method, "metrics": metrics}
    log(f"Humanizer ({method}): clichés {mb['ai_cliches']} → {ma['ai_cliches']}", "ok")
    esc = lambda s: html.escape(s).replace("\n", "<br>")
    display(HTML(f"""<table style="width:100%;border-collapse:collapse;font-family:sans-serif;font-size:14px">
      <tr><th style="padding:8px;background:#fee2e2;width:50%">BEFORE</th><th style="padding:8px;background:#d1fae5">AFTER</th></tr>
      <tr><td style="padding:10px;vertical-align:top;border:1px solid #eee">{esc(before)}</td>
          <td style="padding:10px;vertical-align:top;border:1px solid #eee">{esc(after)}</td></tr></table>"""))
    display(metrics)
    return after


if AUTO_RUN:
    safe_run(run_humanizer)
# Reuse anywhere:  new_text = run_humanizer("""your AI draft here""")


#@title ⭐ Cell 7 — Local SEO & Google Business Profile Review Workflow
# Input (first one found wins): CSV file → published Google Sheet CSV link → pasted text → demo.
# Nothing is posted anywhere: responses are queued for human approval.

REVIEWS_CSV_PATH = ""        # e.g. "/content/drive/MyDrive/SEO/gbp_reviews.csv" (columns: reviewer, rating, review, date)
REVIEWS_SHEET_CSV_URL = ""   # Sheet → Share "Anyone with link" → https://docs.google.com/spreadsheets/d/<ID>/export?format=csv
RAW_REVIEWS_TEXT = """
Priya S. | 5 | Brilliant 11+ tuition. My daughter's confidence grew so much and the weekly mock tests were really helpful.
James T. | 2 | Lessons were fine but communication was poor and a class was cancelled with no notice.
Aisha K. | 4 | Good GCSE Maths support, tutors are patient. Would like more homework feedback.
Mark D. | 3 | It was okay. Online platform was a bit confusing at first.
"""
def response_signoff():
    return f"The {CONFIG['BRAND_NAME']} Team"

def review_system():
    return f"""You write Google Business Profile replies for {CONFIG['BRAND_NAME']}, a UK tuition provider
(11+ tuition, GCSE Maths, mock tests; area: {CONFIG['SERVICE_AREA']}).
Rules: British English; warm, human, 40–90 words; thank the reviewer by first name; mention ONE relevant service
naturally (no keyword stuffing); never reveal or guess a child's name, school, grades or any personal detail not in
the review; never offer incentives; for negative/neutral reviews apologise sincerely without being defensive and
invite them to contact {CONFIG['CONTACT_EMAIL']} so you can put it right. Sign off as "{response_signoff()}"."""


def _normalise_reviews(df):
    m = {}
    for c in df.columns:
        lc = c.lower().strip()
        if lc in ("reviewer", "name", "author", "reviewer name"): m[c] = "reviewer"
        elif lc in ("rating", "stars", "star rating", "score"): m[c] = "rating"
        elif lc in ("review", "text", "comment", "review text", "content"): m[c] = "review"
        elif lc in ("date", "created", "time", "review date"): m[c] = "date"
    df = df.rename(columns=m)
    for col in ("reviewer", "rating", "review", "date"):
        if col not in df:
            df[col] = None
    df["rating"] = pd.to_numeric(df["rating"].astype(str).str.extract(r"(\d)")[0], errors="coerce")
    df["reviewer"] = df["reviewer"].fillna("Parent").astype(str)
    return df[["reviewer", "rating", "review", "date"]].dropna(subset=["review"])


def parse_raw_reviews(raw):
    rows = []
    blocks = [l.strip() for l in raw.strip().splitlines() if l.strip()] if "|" in raw else \
             [b.strip() for b in re.split(r"\n\s*\n", raw.strip()) if b.strip()]
    for b in blocks:
        parts = [p.strip() for p in b.split("|")]
        if len(parts) >= 3:
            rows.append({"reviewer": parts[0], "rating": parts[1], "review": " | ".join(parts[2:])})
        else:
            rows.append({"reviewer": "Parent", "rating": None, "review": b})
    return pd.DataFrame(rows)


def load_reviews():
    if REVIEWS_CSV_PATH:
        if REVIEWS_CSV_PATH.startswith("/content/drive"):
            mount_drive()
        if os.path.exists(REVIEWS_CSV_PATH):
            return _normalise_reviews(pd.read_csv(REVIEWS_CSV_PATH)), "csv"
        log(f"Review CSV not found: {REVIEWS_CSV_PATH}", "warn")
    if REVIEWS_SHEET_CSV_URL:
        r = http_get(REVIEWS_SHEET_CSV_URL)
        if r is not None and r.status_code == 200 and "<html" not in r.text[:200].lower():
            return _normalise_reviews(pd.read_csv(io.StringIO(r.text))), "google_sheet"
        log("Google Sheet not readable — check it's shared as 'Anyone with the link'.", "warn")
    if RAW_REVIEWS_TEXT.strip():
        return _normalise_reviews(parse_raw_reviews(RAW_REVIEWS_TEXT)), "pasted"
    return pd.DataFrame(columns=["reviewer", "rating", "review", "date"]), "none"


def classify(rating, text):
    lex, score = lexicon_sentiment(text)
    if pd.notna(rating):
        if rating >= 4:
            return "Negative" if score <= -2 else "Positive"
        if rating <= 2:
            return "Negative"
        return "Negative" if score <= -2 else "Neutral"
    return lex


def template_reply(name, sentiment, text):
    first = name.split()[0] if name else "there"
    service = "GCSE Maths" if re.search(r"gcse|maths", text, re.I) else "11+ preparation"
    if sentiment == "Positive":
        return (f"Thank you so much, {first}! We're delighted to hear our {service} support has made a difference. "
                f"It's lovely to know the effort is paying off, and we'll pass your kind words on to the tutors. {response_signoff()}")
    if sentiment == "Neutral":
        return (f"Thank you for your feedback, {first}. We're glad parts of our {service} have been useful, and we'd love "
                f"to hear how we can make it better. Please drop us a line at {CONFIG['CONTACT_EMAIL']}. {response_signoff()}")
    return (f"Hi {first}, thank you for telling us, and we're genuinely sorry this fell short. That's not the experience "
            f"we want for any family. Please email {CONFIG['CONTACT_EMAIL']} so we can look into it and put things right. {response_signoff()}")


def draft_reply(row, sentiment):
    prompt = (f"Review by {row['reviewer']} ({row['rating'] if pd.notna(row['rating']) else 'no'} stars, "
              f"sentiment: {sentiment}):\n\"{row['review']}\"\nWrite the reply only.")
    reply = ask_gemini(prompt, system=review_system(), temperature=0.7)
    return (reply, "gemini") if reply else (template_reply(row["reviewer"], sentiment, row["review"]), "template")


def run_reviews():
    reviews, src = load_reviews()
    if reviews.empty:
        log("No reviews found.", "warn")
        RESULTS["reviews"] = {"source": src, "queue": pd.DataFrame()}
        return
    out = []
    for _, r in reviews.iterrows():
        s = classify(r["rating"], r["review"])
        reply, how = draft_reply(r, s)
        out.append({"reviewer": r["reviewer"], "rating": r["rating"], "sentiment": s, "review": r["review"],
                    "draft_response": reply, "drafted_by": how, "priority": {"Negative": 1, "Neutral": 2}.get(s, 3),
                    "status": "PENDING_APPROVAL", "approved": False})
    queue = pd.DataFrame(out).sort_values("priority").reset_index(drop=True)
    RESULTS["reviews"] = {"source": src, "queue": queue}
    path = save_df(queue, "gbp_review_response_queue")
    log(f"{len(queue)} reviews ({src}) → {queue['sentiment'].value_counts().to_dict()} | queue saved: {path}", "ok")
    display(queue[["reviewer", "rating", "sentiment", "review", "draft_response", "status"]])
    print("👉 Edit/approve in the CSV (set approved=True), then post the replies manually in Google Business Profile.")


if AUTO_RUN:
    safe_run(run_reviews)


#@title 📣 Cell 8 — AI-Assisted Digital PR & Outreach Generator
# Finds UK parenting/education outlets via Google News RSS (+ your own RSS feeds) and drafts pitches.
# Drafts only — find the right editor contact yourself and send manually.

PR_SEARCH_QUERIES = ["11 plus exam parents", "grammar school admissions", "GCSE maths revision tips",
                     "parenting blog exam stress", "school newsletter revision", "UK education tutoring"]
PR_RSS_FEEDS = []          # add any RSS/Atom feed URLs of blogs, local school news, education publications
PR_PITCH_LIMIT = 5         # Gemini calls (free tier friendly)
EXCLUDE_SOURCES = {"YouTube", "Facebook", "Instagram"}

def pr_system():
    return f"""You write short, personalised PR outreach emails for {CONFIG['BRAND_NAME']}, a UK tuition provider
(11+, GCSE Maths, mock tests). Spokesperson: {CONFIG['SPOKESPERSON']}. Free resource: {CONFIG['FREE_RESOURCE_URL']}.
Rules: British English; 110–160 words; reference the outlet's recent article specifically; offer either an expert
comment/quote for parents or the free resource for their readers; one clear ask; no hype, no flattery overload;
never invent statistics, awards, results or credentials; no attachments; friendly sign-off placeholder [Your name]."""

PARENT_TERMS = ["parent", "11+", "11 plus", "grammar", "gcse", "maths", "exam", "revision", "school", "pupil",
                "child", "tutor", "mock", "sats", "year 6", "year 11"]


def _rss_entries(url, query_label, n=10):
    import feedparser
    r = http_get(url, quiet=True)
    if r is None or r.status_code != 200:
        return []
    feed = feedparser.parse(r.content)
    feed_title = feed.feed.get("title", urlparse(url).netloc)
    out = []
    for e in feed.entries[:n]:
        out.append({"outlet": (e.get("source") or {}).get("title") or feed_title, "article": e.get("title", ""),
                    "link": e.get("link", ""), "published": e.get("published", ""), "found_via": query_label})
    return out


def collect_prospects():
    rows = []
    for q in PR_SEARCH_QUERIES:
        url = f"https://news.google.com/rss/search?q={quote_plus(q)}+when:60d&hl=en-GB&gl=GB&ceid=GB:en"
        rows += _rss_entries(url, q)
    for f in PR_RSS_FEEDS:
        rows += _rss_entries(f, "custom feed")
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df[~df["outlet"].isin(EXCLUDE_SOURCES)]
    df["relevance"] = df["article"].str.lower().apply(lambda t: sum(term in t for term in PARENT_TERMS))
    df = df.sort_values("relevance", ascending=False).drop_duplicates("outlet").reset_index(drop=True)
    return df


def _demo_prospects():
    return pd.DataFrame([
        {"outlet": "Demo Parenting Magazine", "article": "How to support your child through 11+ exam nerves",
         "link": "https://example.org/parenting", "published": "", "found_via": "demo", "relevance": 4},
        {"outlet": "Demo Local School Newsletter", "article": "Year 11 mock exam timetable and revision tips",
         "link": "https://example.org/school", "published": "", "found_via": "demo", "relevance": 4},
        {"outlet": "Demo Education Weekly", "article": "GCSE maths results gap widens across regions",
         "link": "https://example.org/edu", "published": "", "found_via": "demo", "relevance": 3}])


def template_pitch(p):
    subject = f"Expert tips for parents on: {p['article'][:60]}"
    body = (f"Hi [Editor name],\n\nI enjoyed your recent piece, \"{p['article']}\". Many of the families we work with "
            f"are asking exactly these questions right now.\n\nIf useful for a follow-up, {CONFIG['SPOKESPERSON']} would be "
            f"happy to share practical, parent-friendly advice on 11+ and GCSE Maths preparation, or your readers are "
            f"welcome to our free mock test: {CONFIG['FREE_RESOURCE_URL']}.\n\nWould either be helpful?\n\n"
            f"Best wishes,\n[Your name]\n{CONFIG['BRAND_NAME']}")
    return subject, body


def generate_pitch(p):
    prompt = (f"Outlet: {p['outlet']}\nTheir recent article: \"{p['article']}\" ({p['link']})\n"
              "Return ONLY JSON: {\"subject\": \"...\", \"body\": \"...\"}")
    data = parse_json_loose(ask_gemini(prompt, system=pr_system(), temperature=0.8), default=None)
    if isinstance(data, dict) and data.get("body"):
        return data.get("subject", ""), data["body"], "gemini"
    s, b = template_pitch(p)
    return s, b, "template"


def run_pr():
    prospects, src = (collect_prospects() if IS_LIVE else pd.DataFrame()), "live"
    if prospects.empty:
        if IS_LIVE:
            log("No prospects from RSS — using demo prospects.", "warn")
        prospects, src = _demo_prospects(), "demo"
    pitches = []
    for _, p in prospects.head(PR_PITCH_LIMIT).iterrows():
        subj, body, how = generate_pitch(p)
        pitches.append({"outlet": p["outlet"], "article": p["article"], "link": p["link"], "subject": subj,
                        "body": body, "drafted_by": how, "status": "DRAFT – human review before sending"})
    pitches = pd.DataFrame(pitches)
    RESULTS["pr"] = {"source": src, "prospects": prospects, "pitches": pitches}
    save_df(prospects, "pr_prospects"); save_df(pitches, "pr_pitches")
    log(f"PR ({src}): {len(prospects)} outlets found, {len(pitches)} pitches drafted", "ok")
    display(prospects.head(15))
    for _, r in pitches.head(2).iterrows():
        display(HTML(f"<div style='border:1px solid #ddd;padding:10px;margin:8px 0;font-family:sans-serif'>"
                     f"<b>{html.escape(r['outlet'])}</b> — <i>{html.escape(r['subject'])}</i><br><br>"
                     f"{html.escape(r['body']).replace(chr(10), '<br>')}</div>"))


if AUTO_RUN:
    safe_run(run_pr)


#@title 📊 Cell 9 — RUN ALL & GENERATE REPORT (one click)
# Re-runs every module, builds an HTML dashboard, saves it to Drive and downloads it.

from jinja2 import Template

PIPELINE = ["run_tech_health", "run_rankings", "run_ai_visibility", "run_qa_gate",
            "run_humanizer", "run_reviews", "run_pr"]

REPORT_TEMPLATE = Template("""<!DOCTYPE html><html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{{ title }}</title>
<style>
 .seo-r{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1f2937;background:#f8fafc;margin:0;padding:24px}
 .seo-r .wrap{max-width:1150px;margin:0 auto}
 .seo-r h1{margin:0 0 4px;font-size:26px}.seo-r .sub{color:#64748b;margin-bottom:22px;font-size:14px}
 .seo-r .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin-bottom:22px}
 .seo-r .card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px}
 .seo-r .metric{font-size:26px;font-weight:700;margin:6px 0 2px}.seo-r .label{font-size:13px;color:#64748b}
 .seo-r .badge{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:600}
 .seo-r .green{background:#d1fae5;color:#065f46}.seo-r .amber{background:#fef3c7;color:#92400e}.seo-r .red{background:#fee2e2;color:#991b1b}
 .seo-r .src{font-size:11px;color:#94a3b8;text-transform:uppercase;letter-spacing:.04em}
 .seo-r section{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:18px;margin-bottom:18px;overflow-x:auto}
 .seo-r h2{font-size:18px;margin:0 0 12px;display:flex;gap:10px;align-items:center}
 .seo-r table{border-collapse:collapse;width:100%;font-size:13px}
 .seo-r th{background:#f1f5f9;text-align:left;padding:7px 8px}.seo-r td{border-top:1px solid #eef2f7;padding:7px 8px;vertical-align:top}
 .seo-r ol li{margin-bottom:6px}.seo-r .pre{white-space:pre-wrap;font-size:13px;background:#f8fafc;padding:10px;border-radius:8px}
</style></head><body><div class="seo-r"><div class="wrap">
<h1>{{ title }}</h1>
<div class="sub">{{ site }} · Generated {{ generated }} · Mode: <b>{{ mode }}</b>{% if prepared_by %} · Prepared by {{ prepared_by }}{% endif %}{% if errors %} · <span class="badge red">{{ errors }} module error(s)</span>{% endif %}</div>
<div class="grid">{% for c in cards %}<div class="card"><span class="badge {{ c.rag }}">{{ c.rag|upper }}</span>
<div class="metric">{{ c.value }}</div><div class="label">{{ c.label }}</div><div class="src">source: {{ c.src }}</div></div>{% endfor %}</div>
{% if notes %}<section><h2>📝 Notes</h2><div class="pre">{{ notes }}</div></section>{% endif %}
<section><h2>🎯 Priority action items</h2><ol>{% for a in actions %}<li>{{ a }}</li>{% else %}<li>No urgent actions 🎉</li>{% endfor %}</ol></section>
{% for s in sections %}<section><h2>{{ s.title }} <span class="badge {{ s.rag }}">{{ s.rag|upper }}</span></h2>{{ s.body }}</section>{% endfor %}
<div class="sub">Human approval required before publishing content, posting review replies or sending outreach.</div>
</div></div></body></html>""")


def _tbl(df, n=15, cols=None):
    if df is None or (hasattr(df, "empty") and df.empty):
        return "<p><i>No data.</i></p>"
    d = df[cols] if cols else df
    return d.head(n).to_html(index=False, escape=True, border=0, na_rep="—")


def _rag(value, green, amber, higher_better=True):
    if value is None:
        return "amber"
    if higher_better:
        return "green" if value >= green else "amber" if value >= amber else "red"
    return "green" if value <= green else "amber" if value <= amber else "red"


REPORT_SECTIONS = {"tech": "Technical health", "rank": "Rankings, geo & trends", "ai": "AI visibility (GEO)",
                   "qa": "Content & schema QA", "humanizer": "Humanizer", "reviews": "GBP reviews", "pr": "Digital PR"}


def generate_report(title=None, prepared_by="", include=None, notes="", download=True):
    """Build the HTML dashboard. include = list of REPORT_SECTIONS keys (default: all)."""
    include = set(include or REPORT_SECTIONS)
    cards, sections, actions = [], [], []
    cur = "tech"

    def add_action(text, first=False):
        if first:
            actions.insert(0, (cur, text))
        else:
            actions.append((cur, text))

    cur = "tech"
    t = RESULTS.get("tech", {})
    issues = t.get("issues_df", pd.DataFrame())
    high = int((issues["severity"] == "High").sum()) if not issues.empty else 0
    med = int((issues["severity"] == "Medium").sum()) if not issues.empty else 0
    rag = "red" if high else "amber" if med else "green"
    cards.append({"k": cur, "label": f"Technical issues ({high} high)", "value": len(issues), "rag": rag, "src": t.get("source", "n/a")})
    for _, r in issues[issues["severity"] == "High"].head(5).iterrows() if not issues.empty else []:
        add_action(f"[Tech] {r['issue']} on {r['url']} → {r['fix']}")
    inx = t.get("indexnow", {})
    sections.append({"k": cur, "title": "🩺 Technical health", "rag": rag,
                     "body": f"<p>IndexNow: <b>{html.escape(str(inx.get('status')))}</b> – {html.escape(str(inx.get('message', '')))}</p>"
                             + _tbl(issues, 25)})

    cur = "rank"
    rk = RESULTS.get("rank", {})
    tr = rk.get("tracking", pd.DataFrame())
    avg_pos = round(tr["avg_position"].dropna().mean(), 1) if not tr.empty and tr["avg_position"].notna().any() else None
    rag = _rag(avg_pos, 10, 20, higher_better=False)
    cards.append({"k": cur, "label": "Avg position (target keywords)", "value": avg_pos or "—", "rag": rag, "src": rk.get("source", "n/a")})
    if not tr.empty:
        for _, r in tr[tr["avg_position"].fillna(99) > 10].head(3).iterrows():
            add_action(f"[Rankings] '{r['keyword']}' averages #{r['avg_position'] if pd.notna(r['avg_position']) else '—'} → improve on-page content & internal links for this keyword.")
    ideas = rk.get("ideas", pd.DataFrame())
    if not ideas.empty and "title" in ideas:
        add_action(f"[Content] Publish next: “{ideas.iloc[0]['title']}”")
    sections.append({"k": cur, "title": "📈 Rankings, geo & trends", "rag": rag, "body":
                     "<h3>Target keywords</h3>" + _tbl(tr) + "<h3>Countries</h3>" + _tbl(rk.get("countries"), 8)
                     + "<h3>UK nations (Google Trends)</h3>" + _tbl(rk.get("regions"), 8)
                     + "<h3>Rising queries</h3>" + _tbl(rk.get("rising"), 12)
                     + "<h3>Blog topic ideas</h3>" + _tbl(ideas, 8)})

    cur = "ai"
    ai = RESULTS.get("ai", {})
    score = ai.get("score")
    rag = _rag(score, 60, 30)
    cards.append({"k": cur, "label": "AI visibility score /100", "value": score if score is not None else "—", "rag": rag, "src": ai.get("source", "n/a")})
    summ = ai.get("summary", pd.DataFrame())
    if not summ.empty:
        for _, r in summ[~summ["brand_mentioned"]].head(3).iterrows():
            add_action(f"[AI/GEO] Not mentioned for “{r['query']}” → create a citable answer page + earn mentions on sites AI engines cite.")
    sections.append({"k": cur, "title": "🤖 AI visibility (GEO)", "rag": rag,
                     "body": _tbl(summ) + "<h3>Competitor mention matrix</h3>" + _tbl(ai.get("matrix"))
                             + "<h3>Share of voice</h3>" + (ai["share_of_voice"].to_html(border=0) if "share_of_voice" in ai else "")})

    cur = "qa"
    qa = RESULTS.get("qa", {})
    gate = qa.get("gate", "not run")
    rag = "green" if gate.startswith("READY") else "amber" if gate.startswith("APPROVED") else "red"
    cards.append({"k": cur, "label": "Pre-publish QA gate", "value": f"{qa.get('needs_fix', '—')} fixes", "rag": rag, "src": qa.get("source", "n/a")})
    cl = qa.get("checklist", pd.DataFrame())
    if not cl.empty:
        for _, r in cl[cl["status"] == "NEEDS FIX"].head(4).iterrows():
            add_action(f"[QA] {r['check']}: {r['recommended_fix']}")
    sections.append({"k": cur, "title": f"✅ Content & schema QA – {html.escape(gate)}", "rag": rag, "body": _tbl(cl, 30)})

    cur = "humanizer"
    hu = RESULTS.get("humanizer", {})
    m = hu.get("metrics")
    after_c = int(m.loc["ai_cliches", "After"]) if m is not None else None
    rag = "green" if after_c == 0 else "amber" if after_c is not None else "red"
    cards.append({"k": cur, "label": "AI clichés left after rewrite", "value": after_c if after_c is not None else "—", "rag": rag, "src": hu.get("method", "n/a")[:20]})
    sections.append({"k": cur, "title": "✍️ Humanizer", "rag": rag, "body":
                     f"<table><tr><th>Before</th><th>After</th></tr><tr><td class='pre'>{html.escape(hu.get('before', ''))}</td>"
                     f"<td class='pre'>{html.escape(hu.get('after', ''))}</td></tr></table>"
                     + (m.to_html(border=0) if m is not None else "")})

    cur = "reviews"
    rv = RESULTS.get("reviews", {})
    q = rv.get("queue", pd.DataFrame())
    neg = int((q["sentiment"] == "Negative").sum()) if not q.empty else 0
    rag = "red" if neg else "amber" if len(q) else "green"
    cards.append({"k": cur, "label": f"Review replies pending ({neg} negative)", "value": len(q), "rag": rag, "src": rv.get("source", "n/a")})
    if neg:
        add_action(f"[Reviews] Reply to {neg} negative review(s) within 24h (drafts ready, need approval).", first=True)
    sections.append({"k": cur, "title": "⭐ GBP review queue", "rag": rag,
                     "body": _tbl(q, 20, ["reviewer", "rating", "sentiment", "review", "draft_response", "status"] if not q.empty else None)})

    cur = "pr"
    pr = RESULTS.get("pr", {})
    pt = pr.get("pitches", pd.DataFrame())
    rag = "green" if len(pt) >= 3 else "amber" if len(pt) else "red"
    cards.append({"k": cur, "label": "Outreach pitches drafted", "value": len(pt), "rag": rag, "src": pr.get("source", "n/a")})
    if len(pt):
        add_action(f"[PR] Review and send {len(pt)} outreach drafts (find editor contacts first).")
    sections.append({"k": cur, "title": "📣 Digital PR", "rag": rag, "body": _tbl(pr.get("prospects"), 12, None)
                     + "<h3>Pitches</h3>" + _tbl(pt, 10, ["outlet", "subject", "body", "status"] if not pt.empty else None)})

    cards = [c for c in cards if c["k"] in include]
    sections = [x for x in sections if x["k"] in include]
    actions = [a for k, a in actions if k in include]
    report = REPORT_TEMPLATE.render(brand=CONFIG["BRAND_NAME"], site=CONFIG["SITE_URL"], mode="LIVE" if IS_LIVE else "DEMO",
                                    title=title or f"SEO & Growth Dashboard – {CONFIG['BRAND_NAME']}",
                                    prepared_by=prepared_by, notes=notes,
                                    generated=dt.datetime.now().strftime("%d %b %Y %H:%M"), cards=cards,
                                    actions=actions[:15], sections=sections, errors=len(RESULTS.get("errors", [])))
    fname = f"seo_report_{dt.datetime.now():%Y%m%d_%H%M}.html"
    local = os.path.join(CONFIG["OUTPUT_DIR"], fname)
    with open(local, "w", encoding="utf-8") as f:
        f.write(report)
    log(f"Report saved: {local}", "ok")

    if CONFIG["SAVE_TO_DRIVE"] and mount_drive():
        try:
            import shutil
            os.makedirs(CONFIG["DRIVE_FOLDER"], exist_ok=True)
            shutil.copy(local, os.path.join(CONFIG["DRIVE_FOLDER"], fname))
            for csv in [c for c in os.listdir(CONFIG["OUTPUT_DIR"]) if c.endswith(".csv")]:
                shutil.copy(os.path.join(CONFIG["OUTPUT_DIR"], csv), os.path.join(CONFIG["DRIVE_FOLDER"], csv))
            log(f"Copied report + CSVs to Drive: {CONFIG['DRIVE_FOLDER']}", "ok")
        except Exception as e:
            log(f"Drive copy failed: {e}", "warn")
    if IN_COLAB and download:
        try:
            from google.colab import files
            files.download(local)
        except Exception as e:
            log(f"Auto-download unavailable ({e}); use the Files panel → {local}", "warn")
    RESULTS["report_path"] = local
    return report


def run_all_and_report():
    RESULTS["errors"] = []
    for name in PIPELINE:
        fn = globals().get(name)
        if fn is None:
            log(f"{name} not defined — run its cell first.", "warn")
            continue
        print(f"\n━━━━━━━━ {name} ━━━━━━━━")
        safe_run(fn)
    return safe_run(generate_report)


# 1) Build the report from what the cells above already produced
if AUTO_RUN:
    _report_html = safe_run(generate_report)
    if _report_html:
        display(HTML(_report_html))

# 2) One-click button to re-run every module and regenerate
try:
    if not AUTO_RUN:
        raise RuntimeError("skip")   # the Control Panel (Cell 10) has its own Report tab
    import ipywidgets as widgets
    _btn = widgets.Button(description="🚀 RUN ALL & GENERATE REPORT", button_style="success",
                          layout=widgets.Layout(width="340px", height="48px"))
    _out = widgets.Output()

    def _on_click(_):
        _out.clear_output()
        with _out:
            rep = run_all_and_report()
            if rep:
                display(HTML(rep))
    _btn.on_click(_on_click)
    display(widgets.VBox([_btn, _out]))
except Exception as e:
    if AUTO_RUN:
        log(f"Button unavailable ({e}). Run: run_all_and_report()", "warn")


#@title 🎛️ Cell 10 — SEO CONTROL PANEL (fill the form → run any module → build the report)
import ipywidgets as W

_S = {"description_width": "170px"}
_FULL = W.Layout(width="96%")


def _txt(label, value="", ph=""):
    return W.Text(value=value, description=label, placeholder=ph, style=_S, layout=_FULL)


def _area(label, value="", rows=4, ph=""):
    return W.Textarea(value=value, description=label, placeholder=ph, rows=rows, style=_S, layout=_FULL)


def _lines(text):
    return [l.strip() for l in text.splitlines() if l.strip()]


def _help(text):
    return W.HTML(f"<div style='color:#475569;font-size:13px;margin:4px 0 10px'>{text}</div>")


# ───────────────────────── TAB 1 · SETUP (requirements form) ─────────────────────────
f_mode = W.ToggleButtons(options=[("Demo (sample data)", "demo"), ("Live (real site + APIs)", "live")],
                         value=CONFIG["MODE"], description="Mode", style=_S)
f_brand = _txt("Brand name", CONFIG["BRAND_NAME"])
f_alias = _txt("Brand aliases (comma)", ", ".join(CONFIG["BRAND_ALIASES"]))
f_site = _txt("Website URL", CONFIG["SITE_URL"], "https://www.example.co.uk")
f_sitemap = _txt("Sitemap URL", CONFIG["SITEMAP_URL"])
f_email = _txt("Contact email", CONFIG["CONTACT_EMAIL"])
f_area = _txt("Service area", CONFIG["SERVICE_AREA"])
f_spokes = _txt("PR spokesperson", CONFIG["SPOKESPERSON"])
f_freeres = _txt("Free resource URL", CONFIG["FREE_RESOURCE_URL"])
f_gkey = W.Password(value=CONFIG["GEMINI_API_KEY"], description="Gemini API key", style=_S, layout=_FULL)
f_gmodel = _txt("Gemini model", CONFIG["GEMINI_MODEL"])
f_ikey = W.Password(value=CONFIG["INDEXNOW_KEY"], description="IndexNow key", style=_S, layout=_FULL)
f_kw = _area("Target keywords (1/line)", "\n".join(CONFIG["TARGET_KEYWORDS"]), 5)
f_tkw = _area("Trends keywords (max 5)", "\n".join(CONFIG["TRENDS_KEYWORDS"]), 5)
f_comp = _area("Competitors (1/line)", "\n".join(CONFIG["COMPETITORS"]), 5)
f_crawl = W.IntSlider(value=CONFIG["CRAWL_LIMIT"], min=5, max=300, step=5, description="Pages to crawl", style=_S)
f_gscjson = _txt("GSC service-account JSON", CONFIG["GSC_SERVICE_ACCOUNT_JSON"])
f_gscprop = _txt("GSC property", CONFIG["GSC_PROPERTY"])
f_gscq = _txt("GSC Queries.csv (fallback)", CONFIG["GSC_QUERIES_CSV"])
f_gscc = _txt("GSC Countries.csv (fallback)", CONFIG["GSC_COUNTRIES_CSV"])
f_drive = W.Checkbox(value=CONFIG["SAVE_TO_DRIVE"], description="Save report + CSVs to Google Drive", indent=False)
f_drivedir = _txt("Drive folder", CONFIG["DRIVE_FOLDER"])
setup_status = W.HTML()


def apply_settings(_=None, quiet=False):
    global IS_LIVE
    old_key = CONFIG["GEMINI_API_KEY"]
    CONFIG.update({
        "MODE": f_mode.value, "BRAND_NAME": f_brand.value.strip(),
        "BRAND_ALIASES": [a.strip() for a in f_alias.value.split(",") if a.strip()],
        "SITE_URL": f_site.value.strip().rstrip("/"), "SITEMAP_URL": f_sitemap.value.strip(),
        "CONTACT_EMAIL": f_email.value.strip(), "SERVICE_AREA": f_area.value.strip(),
        "SPOKESPERSON": f_spokes.value.strip(), "FREE_RESOURCE_URL": f_freeres.value.strip(),
        "GEMINI_API_KEY": f_gkey.value.strip(), "GEMINI_MODEL": f_gmodel.value.strip(),
        "INDEXNOW_KEY": f_ikey.value.strip(), "TARGET_KEYWORDS": _lines(f_kw.value),
        "TRENDS_KEYWORDS": _lines(f_tkw.value)[:5], "COMPETITORS": _lines(f_comp.value),
        "CRAWL_LIMIT": f_crawl.value, "GSC_SERVICE_ACCOUNT_JSON": f_gscjson.value.strip(),
        "GSC_PROPERTY": f_gscprop.value.strip(), "GSC_QUERIES_CSV": f_gscq.value.strip(),
        "GSC_COUNTRIES_CSV": f_gscc.value.strip(), "SAVE_TO_DRIVE": f_drive.value,
        "DRIVE_FOLDER": f_drivedir.value.strip()})
    IS_LIVE = CONFIG["MODE"] == "live"
    if CONFIG["GEMINI_API_KEY"] != old_key or (CONFIG["GEMINI_API_KEY"] and GEMINI_CLIENT is None):
        globals()["GEMINI_CLIENT"] = None
        init_gemini()
    if not CONFIG["GEMINI_API_KEY"]:
        globals()["GEMINI_CLIENT"] = None
    ok = lambda b: "🟢" if b else "⚪"
    setup_status.value = (f"<div style='padding:8px 12px;background:#f1f5f9;border-radius:8px;margin-top:8px'>"
                          f"<b>Saved.</b> Mode: <b>{'LIVE' if IS_LIVE else 'DEMO'}</b> · {ok(GEMINI_CLIENT is not None)} Gemini · "
                          f"{ok(CONFIG['INDEXNOW_KEY'])} IndexNow · {ok(os.path.exists(CONFIG['GSC_SERVICE_ACCOUNT_JSON']) or CONFIG['GSC_QUERIES_CSV'])} Search Console · "
                          f"Site: {html.escape(CONFIG['SITE_URL'])}</div>")


b_save = W.Button(description="💾 Save settings", button_style="primary", layout=W.Layout(width="220px", height="40px"))
b_save.on_click(apply_settings)

tab_setup = W.VBox([
    _help("Fill in your details once and click <b>Save settings</b>. Each Run button saves them automatically too. "
          "<b>Demo</b> uses sample data. Switch to <b>Live</b> once your website and keys are filled in."),
    f_mode, W.HTML("<h4>🏫 Business</h4>"), f_brand, f_alias, f_site, f_sitemap, f_email, f_area, f_spokes, f_freeres,
    W.HTML("<h4>🔑 Keys (stored only in this session)</h4>"), f_gkey, f_gmodel, f_ikey,
    W.HTML("<h4>🎯 Keywords & competitors</h4>"), f_kw, f_tkw, f_comp, f_crawl,
    W.HTML("<h4>📊 Search Console (optional)</h4>"), f_gscjson, f_gscprop, f_gscq, f_gscc,
    W.HTML("<h4>💾 Output</h4>"), f_drive, f_drivedir, b_save, setup_status])


# ───────────────────────── generic module tab builder ─────────────────────────
def module_tab(intro, controls, fn_name, label, before=None, after=None):
    out = W.Output(layout=W.Layout(border="1px solid #e5e7eb", padding="8px", max_height="900px", overflow="auto"))
    btn = W.Button(description=f"▶ Run {label}", button_style="success", layout=W.Layout(width="260px", height="40px"))
    clear = W.Button(description="Clear output", layout=W.Layout(width="140px", height="40px"))

    def run(_):
        out.clear_output()
        with out:
            apply_settings(quiet=True)
            if before:
                before()
            btn.disabled, btn.description = True, "⏳ Running…"
            try:
                res = safe_run(globals()[fn_name])
                if after:
                    after(res)
            finally:
                btn.disabled, btn.description = False, f"▶ Run {label}"
    btn.on_click(run)
    clear.on_click(lambda _: out.clear_output())
    return W.VBox([_help(intro), *controls, W.HBox([btn, clear]), out])


def _set(**kw):
    globals().update(kw)


# ───────────────────────── TAB 2 · TECHNICAL ─────────────────────────
t_links = W.IntSlider(value=CONFIG["LINK_CHECK_LIMIT"], min=0, max=500, step=10, description="Extra links to check", style=_S)
t_ping = W.Checkbox(value=False, description="Ping IndexNow with healthy URLs after the audit", indent=False)
t_urls = _area("URLs to ping now", "", 4, "One URL per line (must be on your site)")
t_dry = W.Checkbox(value=True, description="Dry run (show what would be sent)", indent=False)
t_pingbtn = W.Button(description="⚡ Send IndexNow ping", button_style="warning", layout=W.Layout(width="240px"))
t_pingout = W.Output()


def _ping(_):
    t_pingout.clear_output()
    with t_pingout:
        apply_settings(quiet=True)
        print(send_indexnow_ping(_lines(t_urls.value), dry_run=t_dry.value))


t_pingbtn.on_click(_ping)
tab_tech = module_tab(
    "Crawls your sitemap and flags 404/500 errors, redirect chains, missing titles and descriptions, H1 problems, noindex pages and broken internal links.",
    [t_links, t_ping], "run_tech_health", "technical audit",
    before=lambda: (CONFIG.update(LINK_CHECK_LIMIT=t_links.value), _set(PING_INDEXNOW_AFTER_AUDIT=t_ping.value)))
tab_tech.children += (W.HTML("<h4>⚡ Instant indexing (IndexNow: Bing, Yandex and others)</h4>"), t_urls, t_dry, t_pingbtn, t_pingout)

# ───────────────────────── TAB 3 · RANKINGS ─────────────────────────
tab_rank = module_tab(
    "Pulls keyword positions and country data from Search Console (API → CSV → demo), "
    "UK nation and city interest plus rising queries from Google Trends, and Google News headlines, then suggests blog topics.",
    [], "run_rankings", "rankings & trends")

# ───────────────────────── TAB 4 · AI VISIBILITY ─────────────────────────
a_queries = _area("Parent questions (1/line)", "\n".join(CONFIG["AI_VISIBILITY_QUERIES"]), 5)
a_limit = W.IntSlider(value=AI_QUERY_LIMIT, min=1, max=15, description="Questions to ask", style=_S)
a_snip = W.Checkbox(value=USE_PUBLIC_SNIPPETS, description="Also use public DuckDuckGo snippets", indent=False)
a_engine = W.Dropdown(options=["ChatGPT", "Perplexity", "Google AI Overview", "Copilot", "Claude", "Other"],
                      description="Engine", style=_S)
a_q = _txt("Question asked", "", "best 11+ tuition in Kent")
a_resp = _area("Pasted answer", "", 6, "Paste the full AI answer, including any links")
a_add = W.Button(description="➕ Add pasted answer", layout=W.Layout(width="220px"))
a_addout = W.Output()


def _add_manual(_):
    a_addout.clear_output()
    with a_addout:
        if not a_resp.value.strip():
            print("Paste an answer first.")
            return
        apply_settings(quiet=True)
        add_manual_response(a_engine.value, a_q.value, a_resp.value)
        a_resp.value = ""
        print(f"Added. {len(MANUAL_AI_RESPONSES)} pasted answer(s) will be included in the next run.")


a_add.on_click(_add_manual)
tab_ai = module_tab(
    "Asks Gemini (with Google Search grounding) the questions parents really ask, then scores whether your brand is mentioned, where it ranks, whether your site is cited, and which competitors show up.",
    [a_queries, a_limit, a_snip, W.HTML("<h4>📋 Add answers from ChatGPT / Perplexity / AI Overviews</h4>"),
     a_engine, a_q, a_resp, a_add, a_addout],
    "run_ai_visibility", "AI visibility check",
    before=lambda: (CONFIG.update(AI_VISIBILITY_QUERIES=_lines(a_queries.value)),
                    _set(AI_QUERY_LIMIT=a_limit.value, USE_PUBLIC_SNIPPETS=a_snip.value)))

# ───────────────────────── TAB 5 · QA GATE ─────────────────────────
q_url = _txt("Draft URL", "", "https://staging.your-site.co.uk/blog/new-post")
q_html = _area("…or paste HTML", "", 5)
q_text = _area("…or paste text/markdown", "", 5)
q_kw = _txt("Focus keyword", FOCUS_KEYWORD)
q_schema = W.SelectMultiple(options=list(SCHEMA_RULES), value=tuple(EXPECTED_SCHEMAS), description="Expected schema", style=_S, rows=3)
q_ok = W.Checkbox(value=False, description="✅ I have reviewed this page (HUMAN APPROVAL)", indent=False)
q_name = _txt("Approver name", "")
tab_qa = module_tab(
    "Checks a draft before it goes live: JSON-LD schema (Course, FAQPage, LocalBusiness), meta title and description, headings, "
    "word count, alt text, internal links and E-E-A-T. If you leave all three inputs empty, it checks a demo draft. Publishing stays blocked until a human approves.",
    [q_url, q_html, q_text, q_kw, q_schema, q_ok, q_name], "run_qa_gate", "QA gate",
    before=lambda: _set(DRAFT_URL=q_url.value, DRAFT_HTML=q_html.value, DRAFT_TEXT=q_text.value,
                        FOCUS_KEYWORD=q_kw.value or "11+ tuition", EXPECTED_SCHEMAS=list(q_schema.value),
                        HUMAN_APPROVAL=q_ok.value, APPROVER_NAME=q_name.value))

# ───────────────────────── TAB 6 · HUMANIZER ─────────────────────────
h_in = _area("AI draft", HUMANIZE_INPUT, 8)
h_out = _area("Rewritten (copy)", "", 8)
tab_hum = module_tab(
    "Rewrites AI-sounding copy in a warm, natural UK-parent tone. Removes clichés like ‘delve’ and ‘crucial’, varies sentence length and switches to British spelling.",
    [h_in], "run_humanizer", "humanizer",
    before=lambda: _set(HUMANIZE_INPUT=h_in.value),
    after=lambda res: setattr(h_out, "value", res or ""))
tab_hum.children += (h_out,)

# ───────────────────────── TAB 7 · REVIEWS ─────────────────────────
r_csv = _txt("Reviews CSV path", REVIEWS_CSV_PATH, "/content/drive/MyDrive/SEO/gbp_reviews.csv")
r_sheet = _txt("Google Sheet CSV link", REVIEWS_SHEET_CSV_URL, "https://docs.google.com/spreadsheets/d/<ID>/export?format=csv")
r_raw = _area("…or paste reviews", RAW_REVIEWS_TEXT.strip(), 6, "Name | Rating | Review text  (one per line)")
tab_rev = module_tab(
    "Reads Google Business Profile reviews, tags each one Positive, Neutral or Negative, and drafts a warm, privacy-safe reply. "
    "Replies are queued for approval and saved as CSV. You post them yourself in GBP.",
    [r_csv, r_sheet, r_raw], "run_reviews", "review workflow",
    before=lambda: _set(REVIEWS_CSV_PATH=r_csv.value.strip(), REVIEWS_SHEET_CSV_URL=r_sheet.value.strip(),
                        RAW_REVIEWS_TEXT=r_raw.value))

# ───────────────────────── TAB 8 · DIGITAL PR ─────────────────────────
p_q = _area("Search topics (1/line)", "\n".join(PR_SEARCH_QUERIES), 5)
p_rss = _area("Extra RSS feeds (1/line)", "\n".join(PR_RSS_FEEDS), 3)
p_lim = W.IntSlider(value=PR_PITCH_LIMIT, min=1, max=15, description="Pitches to draft", style=_S)
tab_pr = module_tab(
    "Finds UK parenting and education outlets from Google News RSS and your own feeds, then drafts a personalised pitch for each one. "
    "These are drafts only: find the right contact and send them yourself.",
    [p_q, p_rss, p_lim], "run_pr", "PR prospecting",
    before=lambda: _set(PR_SEARCH_QUERIES=_lines(p_q.value), PR_RSS_FEEDS=_lines(p_rss.value), PR_PITCH_LIMIT=p_lim.value))

# ───────────────────────── TAB 9 · FINAL REPORT ─────────────────────────
rep_title = _txt("Report title", f"SEO & Growth Report – {CONFIG['BRAND_NAME']}")
rep_by = _txt("Prepared by", "")
rep_notes = _area("Notes for the reader", "", 3, "e.g. Focus this month: GCSE Maths landing pages")
rep_secs = {k: W.Checkbox(value=True, description=v, indent=False) for k, v in REPORT_SECTIONS.items()}
rep_rerun = W.Checkbox(value=True, description="Re-run the selected modules before building the report", indent=False)
rep_dl = W.Checkbox(value=True, description="Auto-download the HTML file", indent=False)
rep_btn = W.Button(description="📊 GENERATE FINAL REPORT", button_style="danger", layout=W.Layout(width="300px", height="46px"))
rep_get = W.Button(description="⬇️ Download last report", layout=W.Layout(width="220px", height="46px"))
rep_log = W.Output(layout=W.Layout(max_height="220px", overflow="auto"))
rep_view = W.Output(layout=W.Layout(border="1px solid #e5e7eb"))
_SEC_FN = {"tech": "run_tech_health", "rank": "run_rankings", "ai": "run_ai_visibility", "qa": "run_qa_gate",
           "humanizer": "run_humanizer", "reviews": "run_reviews", "pr": "run_pr"}
_BEFORE = {"tech": lambda: (CONFIG.update(LINK_CHECK_LIMIT=t_links.value), _set(PING_INDEXNOW_AFTER_AUDIT=t_ping.value)),
           "ai": lambda: (CONFIG.update(AI_VISIBILITY_QUERIES=_lines(a_queries.value)), _set(AI_QUERY_LIMIT=a_limit.value, USE_PUBLIC_SNIPPETS=a_snip.value)),
           "qa": lambda: _set(DRAFT_URL=q_url.value, DRAFT_HTML=q_html.value, DRAFT_TEXT=q_text.value, FOCUS_KEYWORD=q_kw.value or "11+ tuition",
                              EXPECTED_SCHEMAS=list(q_schema.value), HUMAN_APPROVAL=q_ok.value, APPROVER_NAME=q_name.value),
           "humanizer": lambda: _set(HUMANIZE_INPUT=h_in.value),
           "reviews": lambda: _set(REVIEWS_CSV_PATH=r_csv.value.strip(), REVIEWS_SHEET_CSV_URL=r_sheet.value.strip(), RAW_REVIEWS_TEXT=r_raw.value),
           "pr": lambda: _set(PR_SEARCH_QUERIES=_lines(p_q.value), PR_RSS_FEEDS=_lines(p_rss.value), PR_PITCH_LIMIT=p_lim.value)}


def _build_report(_):
    rep_log.clear_output(); rep_view.clear_output()
    rep = None
    chosen = [k for k, cb in rep_secs.items() if cb.value]
    with rep_log:
        if not chosen:
            print("Tick at least one section.")
            return
        apply_settings(quiet=True)
        rep_btn.disabled, rep_btn.description = True, "⏳ Building…"
        try:
            if rep_rerun.value:
                RESULTS["errors"] = []
                for k in chosen:
                    print(f"━━ {REPORT_SECTIONS[k]} ━━")
                    if k in _BEFORE:
                        _BEFORE[k]()
                    safe_run(globals()[_SEC_FN[k]])
            rep = safe_run(generate_report, title=rep_title.value, prepared_by=rep_by.value,
                           include=chosen, notes=rep_notes.value, download=rep_dl.value)
        finally:
            rep_btn.disabled, rep_btn.description = False, "📊 GENERATE FINAL REPORT"
    if rep:
        with rep_view:
            display(HTML(rep))


def _download_last(_):
    with rep_log:
        path = RESULTS.get("report_path")
        if not path:
            print("No report yet — click Generate first.")
        elif IN_COLAB:
            from google.colab import files
            files.download(path)
        else:
            print(f"Report file: {path}")


rep_btn.on_click(_build_report)
rep_get.on_click(_download_last)
tab_report = W.VBox([
    _help("Fill in the report details, tick the sections you want, then click <b>Generate</b>. "
          "The dashboard appears below, downloads as an HTML file and is copied to Google Drive if you turned that on in Setup."),
    rep_title, rep_by, rep_notes, W.HTML("<h4>Sections to include</h4>"),
    W.GridBox(list(rep_secs.values()), layout=W.Layout(grid_template_columns="repeat(3, 1fr)", width="96%")),
    rep_rerun, rep_dl, W.HBox([rep_btn, rep_get]), rep_log, rep_view])

# ───────────────────────── ASSEMBLE ─────────────────────────
_tabs = [("⚙️ Setup", tab_setup), ("🩺 Technical", tab_tech), ("📈 Rankings", tab_rank), ("🤖 AI Visibility", tab_ai),
         ("✅ QA Gate", tab_qa), ("✍️ Humanizer", tab_hum), ("⭐ Reviews", tab_rev), ("📣 Digital PR", tab_pr),
         ("📊 Final Report", tab_report)]
PANEL = W.Tab(children=[t for _, t in _tabs])
for i, (name, _) in enumerate(_tabs):
    PANEL.set_title(i, name)
apply_settings(quiet=True)
display(W.HTML("<h2 style='margin:4px 0'>🎓 UK Tuition SEO Control Panel</h2>"
               "<div style='color:#64748b;margin-bottom:8px'>Start in ⚙️ Setup → run any tab → 📊 Final Report</div>"), PANEL)

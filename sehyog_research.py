"""Deep research for a topic: live Google-grounded research, autocomplete keyword demand,
competitor page analysis and Sehyog internal-link discovery. All free, no keys beyond Gemini."""
import re
import json
import time
import concurrent.futures as cf
from urllib.parse import urlparse, quote_plus

import requests
from bs4 import BeautifulSoup

import sehyog_config as cfg
import sehyog_ai as ai

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36", "Accept-Language": "en-GB,en;q=0.9"}
HOST = urlparse(cfg.SITE_URL).netloc.replace("www.", "")


# ───────────────────────── 1 · keyword demand (Google + DuckDuckGo autocomplete) ─────────────────────────
def _google_suggest(q):
    r = requests.get("https://suggestqueries.google.com/complete/search",
                     params={"client": "firefox", "hl": "en-GB", "gl": "gb", "q": q}, headers=UA, timeout=6)
    r.raise_for_status()
    data = json.loads(r.content.decode("utf-8", "ignore"))
    return [s for s in data[1] if isinstance(s, str)]


def _ddg_suggest(q):
    r = requests.get("https://duckduckgo.com/ac/", params={"q": q, "kl": "uk-en", "type": "list"},
                     headers=UA, timeout=6)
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
    for s in seeds:
        got = []
        for name, fn in (("Google", _google_suggest), ("DuckDuckGo", _ddg_suggest)):
            try:
                got = fn(s)
                if got:
                    source_used.add(name)
                    break
            except Exception:
                continue
        for rank, g in enumerate(got[:10]):
            g = re.sub(r"\s+", " ", g.lower()).strip()
            if len(g) < 4:
                continue
            counts.setdefault(g, {"keyword": g, "hits": 0, "best_rank": 99})
            counts[g]["hits"] += 1
            counts[g]["best_rank"] = min(counts[g]["best_rank"], rank + 1)
        time.sleep(0.25)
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
        "Live web research: search grounding unavailable on this key, used model knowledge")
    return text, sources


# ───────────────────────── 3 · competitor pages ─────────────────────────
def _page_outline(src):
    """Resolve a grounding redirect and read the real page: final URL, title, description, headings."""
    try:
        r = requests.get(src["uri"], headers=UA, timeout=8, allow_redirects=True)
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


def build_strategy(topic, audience, ctype, words, research, keywords, competitors, focus_kw, api_key=None):
    data = ai.ask_json(strategy_prompt(topic, audience, ctype, words, research, keywords, competitors, focus_kw),
                       system=STRATEGY_SYSTEM, temperature=0.6, api_key=api_key)
    for k, default in (("secondary_keywords", []), ("lsi_terms", []), ("outline", []), ("faqs", []),
                       ("title_candidates", []), ("description_candidates", [])):
        if not isinstance(data.get(k), list):
            data[k] = default
    data["primary_keyword"] = (focus_kw or data.get("primary_keyword") or topic).strip()
    data["slug"] = re.sub(r"[^a-z0-9-]+", "-", (data.get("slug") or data["primary_keyword"]).lower()).strip("-")[:75]
    return data

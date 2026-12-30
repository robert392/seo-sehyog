"""Panel 5 · Page SEO Checker (strict).

For one page, using every source available (rendered HTML, pasted HTML or Angular template, and the Angular source in
the connected GitHub repository), this produces evidence-based recommendations. Every recommendation states:
existing element, weakness, recommended improvement, exact replacement content or code, implementation location,
priority, and the reason (SEO purpose and likely impact).

Rules followed (by the checks and the AI prompt):
- recommend only what improves relevance, usefulness, crawlability, internal linking or accessibility;
- never score optional tags (Open Graph, Twitter, charset…) as ranking problems;
- never invent search volumes, competition, positions or results;
- report duplication / cannibalisation only when other pages give evidence.
Ends with an implementation checklist and a validation report (re-check the updated code against the first run).
"""
import concurrent.futures as cf
import datetime as dt
import html as htmllib
import json
import os
import re
from collections import Counter
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup, Comment

PANEL = {"id": "report", "phase": 5, "title": "Page Checker", "subtitle": "Strict on-page SEO review for any page"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
PRI = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Pass": 4, "Info": 5}
PRI_COLOR = {"Critical": "#FF5C7A", "High": "#FFB020", "Medium": "#5B9BFF", "Low": "#8C98B3", "Pass": "#2ED3A0", "Info": "#6B7A99"}
PENALTY = {"Critical": 45, "High": 22, "Medium": 10, "Low": 3}
# scored areas = what actually affects ranking or access to the page
CATS = {"Relevance": 30, "Content": 25, "Crawlability": 20, "Internal links": 10, "Accessibility": 10, "Structured data": 5}
STOP = set("""a an and are as at be by for from has have how i in is it its of on or our that the this to was we what
when where which who why will with you your can do does not more most into than then them they their there these those
about also all any but each get just like may new one only out over so some such up us use very well would per via own
sehyog academy""".split())
GENERIC_ANCHOR = re.compile(r"^(click here|here|read more|more|learn more|this|link|go|details|view|see more|know more)$", re.I)
CTA_WORDS = re.compile(r"\b(book|enrol|enroll|register|sign up|join|start|try|call|contact|get started|apply|download|"
                       r"free (trial|demo|assessment|consultation)|whatsapp)\b", re.I)
TRUST_WORDS = re.compile(r"\b(review|testimonial|rated|stars?|trustpilot|qualified|experienced|dbs|accredited|years of|"
                         r"success rate|students? (passed|helped)|parents say|case stud)", re.I)
MIN_WORDS = {"Course / service page": 700, "Blog / guide": 1000, "Location page": 600, "Homepage": 500,
             "Landing page": 450, "Other": 400}


def _secret(name):
    try:
        v = st.secrets.get(name)
        if v:
            return str(v).strip()
    except Exception:
        pass
    return os.environ.get(name, "").strip()


# ═══════════════════════════════════════ sources ═══════════════════════════════════════
def fetch_url(url):
    """Raw HTML, or the Chrome-rendered HTML when the page is a JavaScript app and a browser is available."""
    r = requests.get(url, headers=UA, timeout=20)
    raw = r.text
    words = len(BeautifulSoup(raw, "html.parser").get_text(" ", strip=True).split())
    if words >= 150:
        return raw, raw, ""
    try:
        import panel2_audit as p2
        ok, _ = p2.browser_available()
        if ok:
            rd = p2.Renderer()
            try:
                res = rd.render(url)
                if res.get("ok"):
                    return res["html"], raw, f"Rendered in Chrome: the raw HTML has only {words} words (Angular builds the page with JavaScript)."
            finally:
                rd.close()
    except Exception:
        pass
    return raw, raw, (f"The raw HTML has only {words} words (JavaScript app) and no browser was available. Paste the rendered HTML "
                      "(DevTools → Elements → Copy outerHTML) for a full content review.")


def repo_files():
    """The Angular project from GitHub (cached for the session), or the one already loaded in Site Audit."""
    S = st.session_state
    if S.get("p2c_files"):
        return S.p2c_files
    token, repo, branch = _secret("GITHUB_TOKEN"), _secret("GITHUB_REPO"), _secret("GITHUB_BRANCH")
    if not (token and repo):
        return None
    import panel2_code as c
    files, images = c.load_from_github(repo, token, branch)
    S.p2c_files, S.p2c_images = files, images
    return files


def repo_context(files, url_path):
    """Route, component, template and global files for one URL path, plus every route's title (for links and cannibalisation)."""
    import panel2_code as c
    routes = c.parse_routes(files)
    clean = url_path.strip("/")
    best = None
    for r in routes:
        if r["redirect"] or r["wildcard"] or r["lazy_children"]:
            continue
        rp = r["path"].strip("/")
        if rp == clean or (clean and rp and (clean.endswith("/" + rp) or rp == clean.split("/")[-1])):
            best = r
            break
        if ":" in rp and clean:
            pat = "^" + re.sub(r":[^/]+", "[^/]+", rp) + "$"
            if re.match(pat, clean) or re.match(pat, clean.split("/")[-1]):
                best = best or r
    ctx = {"route": best, "routes": routes, "template_path": None, "template": "", "ts_path": None, "ts": "",
           "index_path": next((p for p in files if p.endswith("src/index.html")), None)}
    if best and best.get("component_file"):
        tp, html = c.component_template(files, best["component_file"])
        ctx.update(template_path=tp, template=html, ts_path=best["component_file"], ts=files.get(best["component_file"], ""))
    ctx["index"] = files.get(ctx["index_path"] or "", "")
    ctx["seo_service"] = any("updateTag(" in v and "description" in v for k, v in files.items() if k.endswith(".ts"))
    return ctx


def prepare(src):
    src = src.replace("\r\n", "\n").strip()
    if src.count("\n") < 5 and len(src) > 1500:
        return BeautifulSoup(src, "html.parser").prettify(), True
    return src, False


def is_template(src):
    has_doc = re.search(r"<html|<head|<!doctype", src, re.I)
    ng = re.search(r"\{\{.*?\}\}|\*ng(If|For)|\[routerLink\]|routerLink=|@if\s*\(|@for\s*\(|\(click\)=|<ng-container|<app-", src)
    return bool(ng) and not has_doc


# ═══════════════════════════════════════ parsing ═══════════════════════════════════════
def _txt(el):
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)) if el else ""


def _line(el):
    return getattr(el, "sourceline", None) or ""


def _tag(el, n=180):
    s = str(el)
    if el.name not in ("title", "h1", "h2", "h3", "h4", "a", "button"):
        s = s[: s.find(">") + 1]
    return re.sub(r"\s+", " ", s)[:n]


def parse(src):
    soup = BeautifulSoup(src, "html.parser")
    for cm in soup.find_all(string=lambda t: isinstance(t, Comment)):
        cm.extract()
    title_el = soup.find("title")
    md = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    ld = []
    for s in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)}):
        try:
            data = json.loads(s.string or s.get_text() or "")
            stack = data if isinstance(data, list) else [data]
            while stack:
                n = stack.pop()
                if isinstance(n, dict):
                    if "@graph" in n:
                        stack += n["@graph"]
                    ld.append((n, _line(s)))
        except Exception:
            ld.append(({"_error": True}, _line(s)))
    body = soup.body or soup
    clone = BeautifulSoup(str(body), "html.parser")
    for t in clone(["script", "style", "noscript", "svg", "template"]):
        t.decompose()
    main = clone.find("main") or clone.find("article") or clone
    for t in main.find_all(["nav", "header", "footer"]):
        t.decompose()
    text = _txt(main)
    return {"soup": soup, "title_el": title_el, "title": _txt(title_el), "desc_el": md,
            "desc": (md.get("content") or "").strip() if md else "",
            "headings": [(int(h.name[1]), _txt(h), _line(h), h) for h in soup.find_all(re.compile(r"^h[1-6]$"))],
            "text": text, "words": re.findall(r"[A-Za-z0-9][A-Za-z0-9'+\-]*", text),
            "paras": [_txt(p) for p in main.find_all("p") if len(_txt(p).split()) >= 5],
            "imgs": soup.find_all("img"), "links": soup.find_all("a"), "ld": ld}


def detect_keyword(p):
    def grams(s, n):
        w = [x.lower() for x in re.findall(r"[A-Za-z0-9+]+", s)]
        return [" ".join(w[i:i + n]) for i in range(len(w) - n + 1) if w[i] not in STOP and w[i + n - 1] not in STOP]
    c = Counter()
    h1 = " ".join(h for l, h, *_ in p["headings"] if l == 1)
    for n in (2, 3):
        for g in grams(p["text"], n):
            c[g] += 1
        for g in grams(p["title"] + " " + h1, n):
            c[g] += 6
        for g in grams(" ".join(h for l, h, *_ in p["headings"] if l == 2), n):
            c[g] += 2
    best = [g for g, _ in c.most_common(10) if not re.fullmatch(r"[\d ]+", g)]
    return best[0] if best else ""


def _has_kw(s, kw):
    if not kw:
        return False
    s = s.lower()
    if kw.lower() in s:
        return True
    parts = [w for w in re.findall(r"[a-z0-9+]+", kw.lower()) if w not in STOP]
    return bool(parts) and all(w in s for w in parts)


def _syll(w):
    g = re.findall(r"[aeiouy]+", w.lower())
    return max(1, len(g) - (1 if w.lower().endswith("e") and len(g) > 1 else 0))


def readability(text):
    sents = [s for s in re.split(r"(?<=[.!?])\s+", text) if len(s.split()) >= 3]
    words = re.findall(r"[A-Za-z']+", text)
    if not sents or not words:
        return None
    return round(206.835 - 1.015 * (len(words) / len(sents)) - 84.6 * (sum(_syll(w) for w in words) / len(words)))


def _find_line(text, needle):
    """Line number of the first occurrence of needle in a source file."""
    if not text or not needle:
        return ""
    i = text.find(needle)
    if i < 0:
        m = re.search(re.escape(needle[:40]).replace("\\ ", r"\s+"), text)
        i = m.start() if m else -1
    return text.count("\n", 0, i) + 1 if i >= 0 else ""


# ═══════════════════════════════════════ findings ═══════════════════════════════════════
class Findings(list):
    def add(self, pri, cat, element, weakness, recommendation, replacement, location, reason, line="", scored=True):
        self.append({"Priority": pri, "Category": cat, "Existing element": element or "(missing)", "Weakness": weakness,
                     "Recommended improvement": recommendation, "Exact replacement": replacement, "Implementation location": location,
                     "Reason": reason, "Line": line, "Scored": scored})

    def ok(self, cat, text):
        self.append({"Priority": "Pass", "Category": cat, "Existing element": "", "Weakness": text, "Recommended improvement": "",
                     "Exact replacement": "", "Implementation location": "", "Reason": "", "Line": "", "Scored": False})


class Loc:
    """Where a change goes: the real Angular file when the repo is connected, otherwise the place in the HTML."""
    def __init__(self, repo, src):
        self.repo, self.src = repo or {}, src

    def meta(self):
        r = self.repo.get("route")
        if r:
            return f"{r['file']} → route {{ path: '{r['path']}' }} (title / data.description, applied by SeoService)"
        return "<head> of the page (Angular: the route's title and data.description)"

    def head(self, what):
        ip = self.repo.get("index_path")
        return f"{ip} (<head>)" if ip and what in ("lang", "viewport", "canonical-global") else "<head> of the page (Angular: SeoService)"

    def body(self, snippet=""):
        tp = self.repo.get("template_path")
        if tp:
            ln = _find_line(self.repo.get("template", ""), snippet)
            return f"{tp}" + (f" line {ln}" if ln else "")
        return "page body"

    def ng_route(self, title, desc):
        r = self.repo.get("route")
        path = r["path"] if r else "page-path"
        return (f"// {r['file'] if r else 'app.routes.ts'}\n{{ path: '{path}', title: {json.dumps(title)}, "
                f"data: {{ description: {json.dumps(desc)} }}, ... }}")


def run_checks(p, kw, ptype, template, url, repo=None, bench=None, others=None):
    f = Findings()
    loc = Loc(repo, "")
    e = htmllib.escape
    title, desc = p["title"], p["desc"]
    h1s = [h for h in p["headings"] if h[0] == 1]
    nwords = len(p["words"])
    fragment = template and nwords < 150
    site_host = (urlparse(url).netloc if url else "www.sehyog.co.uk").replace("www.", "")
    soup = p["soup"]
    kwt = _kw_title(kw) if kw else "Main keyword"
    route = (repo or {}).get("route")

    # ── Relevance: title, meta description, H1, keyword placement ──
    if not template or route:
        r_title = (route or {}).get("title") or title
        r_desc = (route or {}).get("description") or desc
        if not r_title:
            f.add("Critical", "Relevance", "<title> missing", "The page has no title, so Google writes its own.",
                  f"Add a unique 50–60 character title that starts with '{kw or 'the main keyword'}'.",
                  f"<title>{e(kwt)} | Sehyog Academy</title>\n\n" + loc.ng_route(f"{kwt} | Sehyog Academy", r_desc or "…"),
                  loc.meta(), "The title is the strongest on-page relevance signal and the clickable headline in results.",
                  _line(p["title_el"]))
        else:
            tl = len(r_title)
            if r_title.strip().lower() in ("sehyog", "sehyog academy", "home") or tl < 25:
                f.add("High", "Relevance", f"<title>{e(r_title)}</title>", f"Generic/short title ({tl} chars) that says nothing about this page.",
                      "Describe the page: keyword first, specific benefit, brand last.",
                      loc.ng_route(f"{kwt} | Sehyog Academy", r_desc or "…"), loc.meta(),
                      "A generic title can't match any specific search and is usually duplicated across pages, so Google can't tell them apart.",
                      _line(p["title_el"]))
            elif tl > 65:
                f.add("Low", "Relevance", f"<title>{e(r_title)}</title>", f"Title is {tl} characters; Google truncates around 60.",
                      "Keep the important words in the first 55–60 characters.", f"<title>{e(r_title[:57].rsplit(' ', 1)[0])}…</title>",
                      loc.meta(), "Truncation hides words from searchers (display only, not a ranking factor).", _line(p["title_el"]))
            if kw and not _has_kw(r_title, kw):
                f.add("High", "Relevance", f"<title>{e(r_title)}</title>", f"The title doesn't contain the target topic '{kw}'.",
                      f"Put '{kw}' (or its closest natural form) at the start.", loc.ng_route(f"{kwt} | Sehyog Academy", r_desc or "…"),
                      loc.meta(), "Matching the searcher's words in the title is one of the clearest relevance signals.", _line(p["title_el"]))
            elif kw:
                f.ok("Relevance", f"Title contains '{kw}'")
        if not r_desc:
            f.add("Medium", "Relevance", '<meta name="description">', "No meta description; Google will pick random page text.",
                  "Write 140–158 characters: who it is for, what they get, the next step.",
                  '<meta name="description" content="…">\n\n' + loc.ng_route(r_title or kwt, "…140–158 characters…"), loc.meta(),
                  "Not a ranking factor, but it is the snippet text: a relevant description improves click-through from the same position.",
                  _line(p["desc_el"]))
        else:
            dl = len(r_desc)
            if dl < 90:
                f.add("Low", "Relevance", f'<meta name="description" content="{e(r_desc)}">', f"Only {dl} characters.",
                      "Expand to 140–158 characters with the benefit and a call to action.", "", loc.meta(),
                      "A fuller snippet gives searchers a reason to choose this result (click-through, not ranking).", _line(p["desc_el"]))
            if kw and not _has_kw(r_desc, kw):
                f.add("Low", "Relevance", f'<meta name="description" content="{e(r_desc[:120])}…">', f"'{kw}' doesn't appear in the description.",
                      "Use the keyword naturally once.", "", loc.meta(),
                      "Google bolds query words in snippets, which draws attention (click-through, not ranking).", _line(p["desc_el"]))
    if not h1s and not fragment:
        f.add("High", "Relevance", "<h1> missing", "The page has no main heading.",
              f"Add one H1 that names the page topic using '{kw or 'the main keyword'}'.", f"<h1>{e(kwt)}</h1>", loc.body("<h1"),
              "The H1 confirms the topic to Google and orients readers; pages without one are weaker for their main query.")
    elif h1s:
        h = h1s[0]
        if kw and not _has_kw(h[1], kw):
            f.add("High", "Relevance", _tag(h[3]), f"The H1 doesn't express the target topic '{kw}'.",
                  "Rewrite the H1 to name the topic in plain words.", f"<h1>{e(kwt)}</h1>", loc.body(h[1]),
                  "The H1 is a strong signal of what the page is about; it should match the main query intent.", h[2])
        for x in h1s[1:]:
            f.add("Medium", "Accessibility", _tag(x[3]), "A second <h1> on the page.", "Keep one H1; make this an H2.",
                  f"<h2>{e(x[1])}</h2>", loc.body(x[1]),
                  "Several H1s blur the page's main topic and break the heading outline for screen readers.", x[2])
    if kw and nwords >= 150:
        first = " ".join(p["words"][:100])
        if not _has_kw(first, kw):
            f.add("Medium", "Relevance", f"First paragraph: “{' '.join(p['words'][:22])}…”", f"'{kw}' isn't mentioned in the first 100 words.",
                  "Introduce the topic in the first sentence.", "See 'Rewritten introduction' in AI recommendations.", loc.body(),
                  "An early, clear statement of the topic confirms relevance and tells readers they're in the right place.")
        wl = " ".join(w.lower() for w in p["words"])
        cnt = len(re.findall(re.escape(kw.lower()), wl))
        dens = 100 * cnt * len(kw.split()) / max(1, nwords)
        if nwords > 300 and dens > 4:
            f.add("Medium", "Content", f"'{kw}' used {cnt}× ({dens:.1f}% of words)", "Repetition reads as keyword stuffing.",
                  "Replace about half of the repeats with natural variations and related terms.", "", loc.body(),
                  "Over-repetition makes copy less useful and can be treated as spam.")

    # ── Headings structure ──
    h2s = [h for h in p["headings"] if h[0] == 2]
    if not fragment and nwords > 400 and len(h2s) < max(2, nwords // 400):
        f.add("Medium", "Content", f"{len(h2s)} H2 section(s) for {nwords} words", "Long text with few sections.",
              f"Break the content into about {max(3, nwords // 300)} H2 sections that each answer one question.",
              "See the recommended outline in AI recommendations.", loc.body(),
              "Clear sections let Google match the page to more specific queries and help readers find answers.")
    for a_, b_ in zip(p["headings"], p["headings"][1:]):
        if b_[0] > a_[0] + 1:
            f.add("Low", "Accessibility", _tag(b_[3]), f"Heading jumps from H{a_[0]} to H{b_[0]}.", f"Use H{a_[0] + 1}; style size with CSS.",
                  f"<h{a_[0] + 1}>{e(b_[1])}</h{a_[0] + 1}>", loc.body(b_[1]), "A logical outline helps assistive technology and content parsing.", b_[2])
            break
    for h in p["headings"]:
        if not h[1]:
            f.add("Low", "Accessibility", _tag(h[3]), "Empty heading.", "Remove it or give it text.", "", loc.body(_tag(h[3])[:30]),
                  "Empty headings create gaps in the outline for screen readers.", h[2])

    # ── Content usefulness ──
    mw = MIN_WORDS.get(ptype, 500)
    if not fragment:
        med = (bench or {}).get("median")
        if nwords < 250:
            f.add("High", "Content", f"{nwords} words of page-specific text", "Too little content to answer the searcher's question.",
                  f"Add the missing sections (see AI recommendations) to reach roughly {mw}+ useful words.", "", loc.body(),
                  "Pages that fully answer the query outperform thin pages; Google's helpful-content systems demote thin pages.")
        elif med and nwords < 0.6 * med:
            f.add("Medium", "Content", f"{nwords} words (top results: median {med})", "Much shorter than the pages already ranking.",
                  "Cover the topics the ranking pages cover (see missing topics), not words for their own sake.", "", loc.body(),
                  "Depth on the subtopics searchers expect is what the ranking pages share.")
        if not TRUST_WORDS.search(p["text"]):
            f.add("Medium", "Content", "No reviews, results or tutor credentials on the page", "Nothing shows experience or trustworthiness.",
                  "Add 2–3 real parent reviews, tutor qualifications and verifiable results.", "", loc.body(),
                  "Experience and trust (E-E-A-T) matter for education decisions; parents look for proof before enquiring.")
        if ptype == "Blog / guide" and not re.search(r"\b(written by|author|reviewed by|updated|published)\b", p["text"][:2000], re.I):
            f.add("Medium", "Content", "No author or date", "Guides without an author and date look less trustworthy.",
                  "Add 'Written by [tutor], [qualification] · Updated [month year]'.", "", loc.body(),
                  "A named, qualified author and freshness support trust for YMYL-adjacent education advice.")
        if not CTA_WORDS.search(p["text"]):
            f.add("Low", "Content", "No call to action", "Visitors have no next step.", "Add a clear CTA after the intro and at the end.",
                  '<a routerLink="/freedemo" class="btn">Book a free assessment</a>', loc.body(),
                  "Conversion, not ranking: turns visits into enquiries.", scored=False)
        fl = readability(p["text"])
        if fl is not None and fl < 40 and nwords > 200:
            f.add("Low", "Content", f"Readability score {fl}", "Dense, hard-to-scan text.", "Shorter sentences and everyday words.", "", loc.body(),
                  "Usefulness for parents and students; not a direct ranking factor.", scored=False)

    # ── Crawlability & indexability ──
    if not template:
        rob = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
        if rob and "noindex" in (rob.get("content") or "").lower():
            f.add("Critical", "Crawlability", _tag(rob), "The page tells Google not to index it.", "Remove noindex if the page should rank.",
                  '<meta name="robots" content="index, follow">', loc.head("robots"), "A noindex page cannot appear in search at all.", _line(rob))
        can = soup.find("link", rel=lambda v: v and "canonical" in v)
        global_can = bool(repo and re.search(r'rel=["\']canonical["\']', repo.get("index") or ""))
        if can is None and not global_can:
            f.add("Medium", "Crawlability", '<link rel="canonical">', "No canonical URL.", "Add a self-referencing canonical.",
                  f'<link rel="canonical" href="{e(url or "https://www.sehyog.co.uk/page")}">', loc.head("canonical"),
                  "Consolidates signals when the same page is reachable by several URLs (slash, parameters).")
        elif can is not None and url and can.get("href", "").rstrip("/") != url.rstrip("/"):
            f.add("High", "Crawlability", _tag(can), f"Canonical points to {can.get('href')}, not this page.",
                  "Point it to this page's own URL (unless this page is truly a duplicate).",
                  f'<link rel="canonical" href="{e(url)}">', loc.head("canonical-global"),
                  "A wrong canonical asks Google to index another URL instead of this one.", _line(can))
        app_root = soup.find(re.compile(r"^app-root$"))
        if app_root is not None and len(_txt(app_root).split()) < 30:
            f.add("Critical", "Crawlability", "<app-root></app-root> with no content", "Content only exists after JavaScript runs.",
                  "Enable server-side rendering or prerendering.", "ng add @angular/ssr   # then prerender public routes",
                  "Angular project (angular.json, app.config.server.ts)",
                  "Google renders JS later and less reliably; AI crawlers usually don't run it at all.", _line(app_root))
        if not soup.find("meta", attrs={"name": "viewport"}):
            f.add("High", "Accessibility", '<meta name="viewport">', "No viewport tag: not mobile-friendly.", "Add the viewport tag.",
                  '<meta name="viewport" content="width=device-width, initial-scale=1">', loc.head("viewport"),
                  "Google indexes the mobile version; without it the page renders as desktop on phones.")
        html_el = soup.find("html")
        if html_el is not None and not html_el.get("lang"):
            f.add("Low", "Accessibility", _tag(html_el), "No language declared.", 'Set lang="en-GB".', '<html lang="en-GB">', loc.head("lang"),
                  "Helps screen readers and confirms language/region.", _line(html_el))
    for el in soup.find_all(attrs={"routerlink": True}):
        if el.name != "a":
            inner = e(_txt(el)[:60])
            f.add("High", "Crawlability", _tag(el), f"Link built on <{el.name}>: no href for Google to follow.",
                  "Use an anchor so a real href is rendered.", f'<a routerLink="{e(el.get("routerlink"))}">{inner}</a>',
                  loc.body(f'routerLink="{el.get("routerlink")}"'),
                  "Google only follows <a href>; the target page loses this internal link and may not be discovered.", _line(el))
    for el in soup.find_all(attrs={"(click)": re.compile(r"navigate|location|window\.open")}):
        if el.name != "a":
            f.add("High", "Crawlability", _tag(el), "Navigation by click handler.", "Replace with <a routerLink>.",
                  '<a routerLink="/target-page">…</a>', loc.body("(click)"), "Click handlers are not crawlable links.", _line(el))

    # ── Internal links ──
    internal, generic = [], []
    for a in p["links"]:
        href = (a.get("href") or a.get("routerlink") or "").strip()
        text = _txt(a) or a.get("aria-label", "") or (a.find("img").get("alt", "") if a.find("img") else "")
        if not href or href.startswith(("mailto:", "tel:")):
            continue
        if href in ("#", "javascript:void(0)", "javascript:;") or href.startswith("javascript:"):
            f.add("Medium", "Internal links", _tag(a), "Link goes nowhere (# or javascript:).", "Point it to the right page.",
                  f'<a routerLink="/target-page">{e(text or "descriptive text")}</a>', loc.body(_tag(a)[:40]),
                  "Wasted link: no page receives it and users hit a dead end.", _line(a))
            continue
        host = urlparse(urljoin("https://www." + site_host + "/", href)).netloc.replace("www.", "")
        if host == site_host or href.startswith("/") or not host:
            internal.append(a)
            if GENERIC_ANCHOR.match(text.strip()):
                generic.append(a)
            if "nofollow" in " ".join(a.get("rel", [])):
                f.add("Medium", "Internal links", _tag(a), "Internal link marked nofollow.", "Remove rel=nofollow.", "", loc.body(_tag(a)[:40]),
                      "Stops this page passing relevance to your own page.", _line(a))
        if not text.strip():
            f.add("Medium", "Accessibility", _tag(a), "Link with no text or label.", "Add visible text or aria-label.", "", loc.body(_tag(a)[:40]),
                  "Google and screen readers can't tell where the link goes.", _line(a))
    for a in generic[:6]:
        f.add("Low", "Internal links", _tag(a), f"Anchor text '{_txt(a)}' says nothing about the target.",
              "Describe the destination in the anchor.", f'<a href="{e(a.get("href") or "")}">see our 11+ mock exam dates</a>',
              loc.body(_txt(a)), "Anchor text tells Google what the linked page is about.", _line(a))
    if not fragment and nwords > 250:
        body_links = [a for a in internal if not a.find_parent(["nav", "header", "footer"])]
        if len(body_links) < 3:
            f.add("Medium", "Internal links", f"{len(body_links)} internal link(s) in the main content", "Few contextual links to related pages.",
                  "Add 3–6 contextual links with descriptive anchors (see AI recommendations).", "", loc.body(),
                  "Contextual internal links spread authority to important pages and help Google understand topic relationships.")
        else:
            f.ok("Internal links", f"{len(body_links)} contextual internal links")

    # ── Images ──
    for i in p["imgs"]:
        alt = i.get("alt")
        src = i.get("src") or i.get("ngsrc") or i.get("data-src") or ""
        if alt is None and not i.get("[alt]") and not i.get("[attr.alt]"):
            f.add("Medium", "Accessibility", _tag(i), "Image has no alt attribute.",
                  "Describe what the image shows in 5–12 words (alt=\"\" only if purely decorative).",
                  re.sub(r"<img", '<img alt="DESCRIBE THE IMAGE (see AI alt suggestions)"', _tag(i, 400), count=1),
                  loc.body(src.split("/")[-1] or "<img"), "Alt text is how Google Images and screen readers understand images.", _line(i))
        elif alt is not None and alt.strip() and re.fullmatch(r"(image|img|photo|picture|logo|banner|icon|\w+\.(png|jpe?g|webp|svg))", alt.strip(), re.I):
            f.add("Low", "Accessibility", _tag(i), f"Alt text '{alt}' doesn't describe the image.", "Write a real description.", "",
                  loc.body(src.split("/")[-1]), "Placeholder alt text gives no information.", _line(i))
    if p["imgs"] and all(i.get("alt") is not None for i in p["imgs"]):
        f.ok("Accessibility", "Every image has an alt attribute")

    # ── Structured data ──
    flat = []
    for n, ln in p["ld"]:
        if n.get("_error"):
            f.add("High", "Structured data", "<script type=\"application/ld+json\">", "Invalid JSON-LD (doesn't parse).",
                  "Replace with the corrected JSON-LD in the Schema tab.", "", loc.body("ld+json"), "Invalid schema is ignored entirely.", ln)
            continue
        t = n.get("@type")
        t = t[0] if isinstance(t, list) else t
        if t:
            flat.append(t)
        need = {"FAQPage": ["mainEntity"], "Course": ["name", "description", "provider"], "Article": ["headline", "author", "datePublished"],
                "EducationalOrganization": ["name", "url"], "Organization": ["name", "url"], "BreadcrumbList": ["itemListElement"],
                "LocalBusiness": ["name", "address"]}.get(t, [])
        miss = [k for k in need if not n.get(k)]
        if miss:
            f.add("Medium", "Structured data", f"{t} JSON-LD", f"Required fields missing or empty: {', '.join(miss)}.",
                  "Complete the block (corrected JSON-LD in the Schema tab).", "", loc.body("ld+json"),
                  "Incomplete schema is not eligible for rich results.", ln)
    q_heads = [h for h in p["headings"] if h[1].endswith("?")]
    if len(q_heads) >= 3 and "FAQPage" not in flat:
        f.add("Low", "Structured data", f"{len(q_heads)} question headings", "Q&A content without FAQPage markup.",
              "Add FAQPage JSON-LD that matches the visible questions (Schema tab).", "", loc.body(q_heads[0][1]),
              "Helps search engines and AI assistants parse the answers; rich result display for FAQs is now limited, so impact is modest.", q_heads[0][2])
    if not flat and not template and not fragment:
        f.add("Low", "Structured data", "No JSON-LD", "No structured data on the page.",
              "Add schema that matches the page type (Schema tab).", "", loc.head("schema"),
              "Not a ranking factor itself; it makes the page eligible for rich results and clearer to AI systems.")

    # ── Angular source evidence (repo) ──
    if repo and repo.get("route") is None and url:
        f.add("Info", "Crawlability", urlparse(url).path or "/", "No matching route found in the repository.",
              "Check the route path; locations below fall back to the HTML.", "", "app routes", "Locations need a route match.", scored=False)
    if repo and repo.get("route") and not repo.get("seo_service") and not (repo["route"].get("description")):
        f.add("High", "Relevance", f"{repo['route']['file']} → path '{repo['route']['path']}'",
              "Nothing in the Angular code sets a per-page meta description or canonical.",
              "Add SeoService (Site Audit → Source code → Fix pack) and set data.description on this route.",
              loc.ng_route(repo['route'].get('title') or f"{kwt} | Sehyog Academy", "…140–158 characters…"), loc.meta(),
              "Without per-route metadata every page shares the same snippet and canonical, which blurs which page should rank.")
    if repo and repo.get("index") and re.search(r'rel=["\']canonical["\']', repo["index"]):
        f.add("High", "Crawlability", f"{repo['index_path']}: global <link rel=\"canonical\">", "One canonical for every page.",
              "Remove it from index.html and set the canonical per route in SeoService.", "<!-- remove the canonical line from index.html -->",
              repo["index_path"], "Every page would claim to be the same URL, so Google may index only one of them.")

    # ── Duplication / cannibalisation (only with evidence from other pages) ──
    if others and kw:
        me = (urlparse(url).path.rstrip("/") or "/") if url else None
        rivals = [o for o in others if o["path"] != me and (_has_kw(o.get("title", ""), kw) or _has_kw(o.get("h1", ""), kw))]
        if rivals:
            f.add("Medium", "Relevance", f"Other pages targeting '{kw}'",
                  "Keyword cannibalisation risk: " + "; ".join(f"{o['path']} (“{o.get('title') or o.get('h1')}”)" for o in rivals[:4]),
                  "Give each page a distinct primary keyword and intent, and link the weaker page to the main one.", "", "route titles / page content",
                  "When several pages target the same query, Google may rotate or rank the wrong page.")
        same_title = [o for o in others if o["path"] != me and title and o.get("title", "").strip().lower() == title.strip().lower()]
        if same_title:
            f.add("High", "Relevance", f"<title>{e(title)}</title>", f"Same title as {len(same_title)} other page(s): " +
                  ", ".join(o["path"] for o in same_title[:5]), "Write a unique title for this page.", "", loc.meta(),
                  "Duplicate titles make pages look interchangeable and split relevance.")

    # ── optional, not scored ──
    if not template:
        og = {m.get("property"): m.get("content") for m in soup.find_all("meta", property=re.compile(r"^og:"))}
        miss = [k for k in ("og:title", "og:description", "og:image") if not og.get(k)]
        if miss:
            f.add("Info", "Structured data", "Open Graph tags", f"Missing: {', '.join(miss)}.", "Optional: add for nicer link previews.",
                  "See the Fixed head tab.", loc.head("og"), "Affects how shares look on WhatsApp/Facebook/LinkedIn; no ranking effect.", scored=False)
    f.sort(key=lambda x: (PRI[x["Priority"]], list(CATS).index(x["Category"]) if x["Category"] in CATS else 9))
    return f


def evidence_checks(f, p, raw, url, kw, others):
    """Angular-rendered metadata vs raw HTML, and inbound internal links measured by the last Site Audit."""
    if raw and url:
        rp = parse(raw)
        rw, dw = len(rp["words"]), len(p["words"])
        if dw >= 150 and rw < 0.2 * dw and not any("app-root" in x["Existing element"] for x in f):
            f.add("Critical", "Crawlability", f"Raw HTML: {rw} words · rendered: {dw} words",
                  "Almost all content appears only after JavaScript runs.", "Prerender this route (Angular SSR / prerender).",
                  "ng add @angular/ssr\n# angular.json → prerender this route", "Angular project (angular.json, app.config.server.ts)",
                  "Google renders JavaScript in a second, delayed wave; most AI crawlers never see JS-only content.")
        if p["title"] and rp["title"] != p["title"]:
            f.add("High", "Crawlability", f"Raw <title>{htmllib.escape(rp['title'] or '(none)')}</title> → rendered <title>{htmllib.escape(p['title'])}</title>",
                  "The real title only exists after JavaScript.", "Prerender so the title is in the HTML the server sends.", "",
                  "Angular project (SSR/prerender)", "Crawlers that don't run JS (and link previews) see the wrong title.")
        if p["desc"] and rp["desc"] != p["desc"]:
            f.add("Medium", "Crawlability", "Meta description set by JavaScript", "The description is missing from the server HTML.",
                  "Prerender this route.", "", "Angular project (SSR/prerender)", "Snippet text may not be picked up reliably.")
    live = st.session_state.get("p2")
    if live and url:
        me = urlparse(url).path.rstrip("/") or "/"
        pg = next((x for x in live.get("pages", []) if (urlparse(x["url"]).path.rstrip("/") or "/") == me), None)
        if pg is not None and me != "/":
            inbound, depth = pg.get("inbound"), pg.get("depth")
            words = [w for w in re.findall(r"[a-z0-9+]+", (kw or "").lower()) if w not in STOP]
            related = [o["path"] for o in (others or []) if o["path"] != me and words and
                       sum(w in (o.get("title", "") + " " + o.get("h1", "")).lower() for w in words) >= max(1, len(words) // 2)][:5]
            if inbound == 0:
                f.add("High", "Internal links", f"{me}: 0 internal links point here (Site Audit)", "Orphan page: nothing on the site links to it.",
                      "Link to it from the menu or from related pages" + (f": {', '.join(related)}" if related else "") + ".",
                      f'<a routerLink="{me}">{htmllib.escape(kw.title() if kw else "descriptive anchor")}</a>',
                      "templates of " + (", ".join(related) if related else "related pages / header / footer"),
                      "Google finds and values pages through internal links; an orphan page gets little or no authority.")
            elif inbound is not None and inbound < 3:
                f.add("Medium", "Internal links", f"{me}: {inbound} internal link(s) point here (Site Audit)", "Weakly linked page.",
                      "Add contextual links from related pages" + (f": {', '.join(related)}" if related else "") + ".",
                      f'<a routerLink="{me}">{htmllib.escape(kw.title() if kw else "descriptive anchor")}</a>',
                      "templates of " + (", ".join(related) if related else "related pages"),
                      "More relevant internal links help this page rank for its topic.")
            if depth is not None and depth > 3:
                f.add("Medium", "Internal links", f"Click depth {depth} (Site Audit)", "More than 3 clicks from the homepage.",
                      "Link it from the menu, footer or a hub page.", "", "header/footer or hub page template",
                      "Deep pages are crawled less often and receive less internal authority.")


def verify_ai(recs, p, src, kw, kit):
    """Check every AI suggestion against hard rules before showing it."""
    fit_t = getattr(kit.seo, "fit_title", None)
    fit_d = getattr(kit.seo, "fit_desc", None)
    page_text = (p["text"] + " " + p["title"] + " " + p["desc"]).lower()
    plain_src = re.sub(r"\s+", " ", src).lower()
    for x in recs:
        notes = []
        rep_ = re.sub(r"<[^>]+>", "", str(x["Exact replacement"])).strip().strip('"')
        el = (x.get("Element") or "").lower()
        if el == "title" and rep_:
            if not 30 <= len(rep_) <= 60 and fit_t:
                fixed = fit_t(rep_)
                x["Exact replacement"] = x["Exact replacement"].replace(rep_, fixed)
                notes.append(f"title shortened to {len(fixed)} characters")
            if kw and not _has_kw(rep_, kw):
                notes.append(f"doesn't contain '{kw}'")
        if el == "meta description" and rep_:
            if not 120 <= len(rep_) <= 160 and fit_d:
                fixed = fit_d(rep_)
                x["Exact replacement"] = x["Exact replacement"].replace(rep_, fixed)
                notes.append(f"description adjusted to {len(fixed)} characters")
        nums = {n for n in re.findall(r"\b\d[\d,.%]*\b", rep_) if n not in ("11", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "12", "13")}
        new_nums = [n for n in nums if n.lower() not in page_text and not re.fullmatch(r"20\d\d", n)]
        if new_nums:
            notes.append(f"contains figures not on the page ({', '.join(new_nums[:3])}): verify before publishing")
        ex = re.sub(r"<[^>]+>", " ", str(x["Existing element"])).strip().lower()
        ex = re.sub(r"\s+", " ", ex)
        if ex and ex != "(missing)" and len(ex) > 8 and ex[:40] not in page_text and ex[:40] not in plain_src:
            notes.append("existing element not found verbatim on the page")
        if notes:
            x["Reason"] = (x["Reason"] + " · Check: " + "; ".join(notes)).strip(" ·")
    return recs


def score(findings, template):
    cats = {}
    for c in CATS:
        pen = sum(PENALTY.get(x["Priority"], 0) for x in findings if x["Category"] == c and x["Scored"])
        cats[c] = max(0, 100 - pen)
    total = sum(cats[c] * CATS[c] for c in cats) / sum(CATS.values())
    if any(x["Priority"] == "Critical" and x["Scored"] for x in findings):
        total = min(total, 59)
    elif any(x["Priority"] == "High" and x["Scored"] for x in findings):
        total = min(total, 79)
    s = int(round(total))
    return s, ("Good to go" if s >= 85 else "Needs improvement" if s >= 60 else "Not ready"), cats


# ═══════════════════════════════════════ benchmark + AI ═══════════════════════════════════════
def benchmark(kit, kw):
    try:
        with cf.ThreadPoolExecutor(1) as ex:
            pages = ex.submit(kit.rs.competitor_pages_for, kw + " UK", 5).result(timeout=12)
    except Exception:
        return None
    pages = [x for x in pages if x.get("words", 0) > 200 and "wikipedia" not in x.get("domain", "")]
    if not pages:
        return None
    ws = sorted(x["words"] for x in pages)
    return {"median": ws[len(ws) // 2], "pages": [{"Site": x["domain"], "Title": x["title"][:80], "Words": x["words"],
                                                  "Headings": len(x.get("headings", []))} for x in pages],
            "headings": [h for x in pages for h in x.get("headings", [])][:100]}


def ai_review(kit, p, kw, ptype, url, bench, findings, repo, others):
    brand = getattr(kit.cfg, "BRAND", "Sehyog Academy")
    site = getattr(kit.cfg, "SITE_URL", "https://www.sehyog.co.uk").rstrip("/")
    links = ""
    if others:
        links = "\n".join(f"- {site}{o['path']}  ({o.get('title') or o.get('h1') or ''})" for o in others[:80])
    outline = "\n".join(f"{'  ' * (l - 1)}H{l}: {t}" for l, t, *_ in p["headings"][:60])
    imgs = "\n".join(f"- src={i.get('src') or i.get('ngsrc') or ''} alt={i.get('alt')!r} near: {_txt(i.find_parent()) [:80]}"
                     for i in p["imgs"][:25])
    found = "\n".join(f"- [{x['Priority']}] {x['Weakness']}" for x in findings if x["Priority"] not in ("Pass", "Info"))[:3000]
    comp = ("Headings used by top UK results for this query:\n" + "\n".join(f"- {h}" for h in bench["headings"][:70])) if bench else \
        "No competitor data available: base topic gaps only on what parents/students need, and say so."
    loc_tpl = (repo or {}).get("template_path") or "page template"
    loc_route = ((repo or {}).get("route") or {}).get("file") or "app.routes.ts"
    route_path = ((repo or {}).get("route") or {}).get("path") or urlparse(url).path.strip("/") if url else ""
    prompt = f"""You are a senior technical SEO and UK education content specialist reviewing ONE page of {brand} ({site}),
a UK tuition provider (11+, KS2/SATs, KS3, GCSE, A-Level, mock exams). Angular site.

PAGE
URL: {url or '(not given)'} · page type: {ptype} · target topic: {kw or '(detect)'}
Title: {p['title'] or '(none)'}
Meta description: {p['desc'] or '(none)'}
Heading outline:
{outline or '(none)'}
Images:
{imgs or '(none)'}
Visible text (first 1600 words):
{' '.join(p['words'][:1600])}

ANGULAR FILES (use these exact paths as implementation locations)
Route file: {loc_route} (route path '{route_path}')
Component template: {loc_tpl}
Component class: {(repo or {}).get('ts_path') or '(unknown)'}

TECHNICAL FINDINGS ALREADY REPORTED (do not repeat these)
{found or '(none)'}

{comp}

OTHER SEHYOG PAGES (the only allowed internal link targets)
{links or '(none known: return internal_links as an empty list)'}

STRICT RULES
- Recommend a change only if it improves search relevance, content usefulness, crawlability, internal linking or accessibility.
- Never recommend changes just to raise a tool score. Never claim optional tags affect rankings.
- Never invent search volumes, competition, Google positions, pass rates, prices, dates or results. No numbers you weren't given.
- Quote the existing element exactly from the page. If it doesn't exist, write "(missing)".
- Replacement content must be final, publishable UK-English copy or exact HTML/Angular code, not placeholders (except names/facts you don't know: use [TUTOR NAME] etc.).
- Parent and student questions must be the real questions those audiences ask about THIS topic in the UK.

Return JSON only:
{{"keywords": {{"primary": "...", "secondary": ["4-8"], "semantic": ["8-15 related entities/terms searchers expect"]}},
 "intent": {{"type": "informational|commercial|transactional|navigational|local", "explanation": "1-2 sentences on what the searcher wants and whether this page satisfies it"}},
 "recommendations": [{{"element": "Title|Meta description|H1|H2|H3|Intro|Body section|Internal link|Image alt|Schema|CTA|Other",
   "existing": "...", "weakness": "...", "recommendation": "...", "replacement": "exact new content or code",
   "location": "exact file path (and route/selector) or <head>", "priority": "Critical|High|Medium|Low",
   "reason": "SEO purpose and the likely impact, honestly stated"}}],
 "outline": [{{"tag": "H2|H3", "text": "...", "covers": "what this section must say"}}],
 "missing_topics": [{{"topic": "...", "why": "which searcher need it serves"}}],
 "faqs_parents": [{{"q": "...", "a": "45-70 words, factual UK context"}}],
 "faqs_students": [{{"q": "...", "a": "45-70 words"}}],
 "internal_links": [{{"anchor": "descriptive anchor", "target": "one URL from the list", "place": "which section/sentence", "reason": "..."}}],
 "image_alts": [{{"src": "...", "current": "...", "recommended": "..."}}],
 "intro": "rewritten opening paragraph, 60-90 words, topic named in the first sentence",
 "schema": {{JSON-LD object for this page (use @graph), or null if the existing schema is already correct}}}}
Give 8-15 recommendations covering title, meta description, H1, H2/H3 structure, intro, missing sections, internal links and image alts."""
    data = kit.ai.ask_json(prompt, temperature=0.3)
    return data if isinstance(data, dict) else None


def ai_to_findings(ai):
    out = []
    for r in (ai or {}).get("recommendations", []) or []:
        if not isinstance(r, dict):
            continue
        pri = r.get("priority", "Medium").title()
        pri = pri if pri in PENALTY else "Medium"
        out.append({"Priority": pri, "Category": "Content", "Existing element": r.get("existing") or "(missing)",
                    "Weakness": r.get("weakness", ""), "Recommended improvement": r.get("recommendation", ""),
                    "Exact replacement": r.get("replacement", ""), "Implementation location": r.get("location", ""),
                    "Reason": r.get("reason", ""), "Line": "", "Scored": False, "Element": r.get("element", "")})
    out.sort(key=lambda x: PRI[x["Priority"]])
    return out


# ═══════════════════════════════════════ generated code ═══════════════════════════════════════
def schema_block(p, ai, kw, ptype, url, kit):
    if ai and isinstance(ai.get("schema"), dict):
        return ai["schema"]
    brand = getattr(kit.cfg, "BRAND", "Sehyog Academy")
    site = getattr(kit.cfg, "SITE_URL", "https://www.sehyog.co.uk").rstrip("/")
    u = url or site + "/page"
    name = p["headings"][0][1] if p["headings"] else (kw.title() if kw else brand)
    org = {"@type": "EducationalOrganization", "@id": site + "/#org", "name": brand, "url": site + "/"}
    g = [org]
    if ptype in ("Course / service page", "Landing page"):
        g.append({"@type": "Course", "name": name, "description": p["desc"] or "[DESCRIPTION]", "provider": {"@id": site + "/#org"}, "inLanguage": "en-GB"})
    if ptype == "Blog / guide":
        g.append({"@type": "Article", "headline": name[:110], "author": {"@type": "Person", "name": "[TUTOR NAME]"},
                  "publisher": {"@id": site + "/#org"}, "datePublished": dt.date.today().isoformat(), "mainEntityOfPage": u})
    faqs = [(x["q"], x["a"]) for x in ((ai or {}).get("faqs_parents", []) + (ai or {}).get("faqs_students", [])) if isinstance(x, dict)]
    if faqs:
        g.append({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]})
    path = [x for x in urlparse(u).path.split("/") if x]
    if path:
        g.append({"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Home", "item": site + "/"}] +
                  [{"@type": "ListItem", "position": i, "name": s.replace("-", " ").title(), "item": site + "/" + "/".join(path[:i - 1])}
                   for i, s in enumerate(path, 2)]})
    return {"@context": "https://schema.org", "@graph": g}


def _route_patch(text, path, title, desc):
    """Set title and data.description on one route object in a routes file."""
    m = re.search(r"\bpath\s*:\s*(['\"`])" + re.escape(path) + r"\1", text)
    if not m:
        return text
    start = text.rfind("{", 0, m.start())
    depth, j = 0, start
    while j < len(text):
        depth += text[j] == "{"
        depth -= text[j] == "}"
        if depth == 0:
            break
        j += 1
    obj = text[start:j + 1]
    new = obj
    js = lambda v: json.dumps(v, ensure_ascii=False)
    tq = js(title).replace('"', "'") if "'" not in title else js(title)
    dq = js(desc).replace('"', "'") if "'" not in desc else js(desc)
    if re.search(r"\btitle\s*:", new):
        new = re.sub(r"\btitle\s*:\s*(['\"`]).*?\1", lambda _: "title: " + tq, new, count=1)
    else:
        new = new.replace(m.group(0), m.group(0) + ", title: " + tq, 1)
    if re.search(r"\bdescription\s*:", new):
        new = re.sub(r"\bdescription\s*:\s*(['\"`]).*?\1", lambda _: "description: " + dq, new, count=1)
    elif re.search(r"\bdata\s*:\s*\{", new):
        new = re.sub(r"\bdata\s*:\s*\{", lambda _: "data: { description: " + dq + ",", new, count=1)
    else:
        new = new.replace("title: " + tq, "title: " + tq + ", data: { description: " + dq + " }", 1)
    return text[:start] + new + text[j + 1:]


def _route_patch_title(text, path, title):
    m = re.search(r"\bpath\s*:\s*(['\"`])" + re.escape(path) + r"\1", text)
    if not m:
        return text
    q = "'" + title.replace("'", "\\'") + "'"
    start = text.rfind("{", 0, m.start())
    end = text.find("}", m.end())
    obj = text[start:end]
    if re.search(r"\btitle\s*:", obj):
        new = re.sub(r"\btitle\s*:\s*(['\"`]).*?\1", lambda _: "title: " + q, obj, count=1)
    else:
        new = obj.replace(m.group(0), m.group(0) + ", title: " + q, 1)
    return text[:start] + new + text[end:]


def _template_patch(html, ai):
    """Safe template fixes: alt text from the AI review, extra <h1> → <h2>, routerLink on span/div/li → <a>."""
    notes = []
    alts = {}
    for a in (ai or {}).get("image_alts", []) or []:
        if isinstance(a, dict) and a.get("src") and a.get("recommended"):
            alts[str(a["src"]).split("/")[-1].split("?")[0]] = a["recommended"]

    def add_alt(m):
        tag = m.group(0)
        if re.search(r"\balt\s*=|\[alt\]|\[attr\.alt\]", tag):
            return tag
        src = re.search(r"(?:ngSrc|src|\[src\])\s*=\s*['\"]([^'\"]+)", tag)
        key = src.group(1).split("/")[-1].split("?")[0] if src else ""
        if key in alts:
            notes.append(f"alt added to {key}")
            return tag.replace("<img", f'<img alt="{htmllib.escape(alts[key], quote=True)}"', 1)
        return tag
    html = re.sub(r"<img\b[^>]*>", add_alt, html, flags=re.I)
    h1 = [m for m in re.finditer(r"<h1\b", html, re.I)]
    for m in reversed(h1[1:]):
        close = html.find("</h1>", m.end())
        if close > 0:
            html = html[:m.start()] + "<h2" + html[m.start() + 3:close] + "</h2>" + html[close + 5:]
            notes.append("extra <h1> changed to <h2>")

    def to_a(m):
        notes.append(f"<{m.group(1)} routerLink> changed to <a routerLink> (check the styling)")
        return f"<a{m.group(2)}>{m.group(3)}</a>"
    html = re.sub(r"<(span|div|li)(\s[^>]*\brouterLink\b[^>]*)>((?:(?!<\1\b).)*?)</\1>", to_a, html, flags=re.I | re.S)
    return html, notes


def page_fix_pack(r, kit):
    """Changed copies of this page's route file and template, with a unified diff."""
    import difflib
    import io
    import zipfile
    repo = r.get("repo") or {}
    files = st.session_state.get("p2c_files") or {}
    route = repo.get("route")
    if not (route and files):
        return None
    t, d = best_title_desc(r["p"], r.get("ai"), r["kw"], r.get("ai_recs"))
    changes, notes = {}, []
    rf = route["file"]
    if d.startswith("["):
        d = route.get("description") or ""
        notes.append("description not changed: run with AI content review (or write one) to set it")
    new_routes = _route_patch(files[rf], route["path"], t, d) if d else _route_patch_title(files[rf], route["path"], t)
    if new_routes != files[rf]:
        changes[rf] = (files[rf], new_routes)
        notes.append(f"{rf}: {'title and description' if d else 'title'} set for route '{route['path']}'")
    tp = repo.get("template_path")
    if tp and tp in files and tp.endswith(".html"):
        new_t, n = _template_patch(files[tp], r.get("ai"))
        if new_t != files[tp]:
            changes[tp] = (files[tp], new_t)
            notes += [f"{tp}: {x}" for x in n]
    if not changes:
        return None
    patch = "".join("".join(difflib.unified_diff(o.splitlines(True), n_.splitlines(True), f"a/{p_}", f"b/{p_}")) for p_, (o, n_) in changes.items())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p_, (_, n_) in changes.items():
            z.writestr(p_, n_)
        z.writestr("page-seo.patch", patch)
        z.writestr("CHANGES.md", "\n".join(f"- {x}" for x in notes) + "\n\nApply with `git apply page-seo.patch`, run `ng build`, check the page.\n")
    return {"zip": buf.getvalue(), "patch": patch, "notes": notes, "changes": changes}


def _kw_title(kw):
    return " ".join(w.upper() if w.lower() in ("gcse", "ks2", "ks3", "sats", "uk", "gl", "cem", "csse", "fsce", "sen") else
                    (w if any(ch.isupper() for ch in w) else w.capitalize()) for w in kw.split())


def best_title_desc(p, ai, kw, recs=None):
    """Title/description to use in generated code: the verified AI rewrite, else the current one if it is fine, else a safe default."""
    brand = "Sehyog Academy"
    title, desc = "", ""
    source = recs if recs is not None else ai_to_findings(ai)
    for x in source or []:
        rep_ = re.sub(r"<[^>]+>", "", str(x.get("Exact replacement", ""))).strip().strip('"')
        el = (x.get("Element") or "").lower()
        if el == "title" and 25 <= len(rep_) <= 65 and not title:
            title = rep_
        if el == "meta description" and 100 <= len(rep_) <= 165 and not desc:
            desc = rep_
    cur_t, cur_d = p["title"], p["desc"]
    good_t = cur_t and 30 <= len(cur_t) <= 65 and (not kw or _has_kw(cur_t, kw)) and cur_t.lower() not in ("sehyog", "sehyog academy")
    title = title or (cur_t if good_t else (f"{_kw_title(kw)} | {brand}" if kw else f"{brand} | Online Tuition UK"))
    desc = desc or (cur_d if cur_d and 110 <= len(cur_d) <= 165 else "[Write 140–158 characters: who it is for, the benefit, and the next step.]")
    return title, desc


def fixed_head(p, ai, kw, url, kit, repo, recs=None):
    site = getattr(kit.cfg, "SITE_URL", "https://www.sehyog.co.uk").rstrip("/")
    t, d = best_title_desc(p, ai, kw, recs)
    u = url or site + "/page"
    e = htmllib.escape
    head = (f'<title>{e(t)}</title>\n<meta name="description" content="{e(d)}">\n<link rel="canonical" href="{e(u)}">\n'
            f'<meta property="og:title" content="{e(t)}">\n<meta property="og:description" content="{e(d)}">\n'
            f'<meta property="og:url" content="{e(u)}">\n<meta property="og:image" content="{site}/assets/og-image.jpg">')
    return head, Loc(repo, "").ng_route(t, d)


# ═══════════════════════════════════════ views ═══════════════════════════════════════
_W = {c: 10.2 for c in "abcdeghknopqsuvxyz"}
_W.update({c: 5.0 for c in "fijlrt"}); _W.update({c: 15.5 for c in "mw"}); _W.update({" ": 5.6})


def _cut(s, limit):
    px = lambda x: sum(_W.get(c, 13.0 if c.isupper() else 10.0) for c in x)
    if px(s) <= limit:
        return s
    out = ""
    for c in s:
        if px(out + c + "…") > limit:
            return out.rstrip() + "…"
        out += c
    return out


def serp_html(title, desc, url):
    e = htmllib.escape
    host = urlparse(url).netloc if url else "www.sehyog.co.uk"
    path = " › ".join(x for x in urlparse(url).path.split("/") if x) if url else ""
    return (f'<div style="background:#fff;border-radius:12px;padding:16px 20px;font-family:Arial,sans-serif;max-width:640px">'
            f'<div style="font-size:14px;color:#202124">Sehyog Academy</div><div style="font-size:12px;color:#4d5156">{e(host)}{" › " + e(path) if path else ""}</div>'
            f'<div style="font-size:20px;color:#1a0dab;margin-top:6px;line-height:1.3">{e(_cut(title or "(no title)", 580))}</div>'
            f'<div style="font-size:14px;color:#4d5156;line-height:1.58;margin-top:3px">{e(_cut(desc or "(no description: Google picks page text)", 1240))}</div></div>')


def code_view(src, findings, only):
    lines = src.split("\n")
    by = {}
    for x in findings:
        if isinstance(x["Line"], int) and x["Priority"] not in ("Pass", "Info"):
            by.setdefault(x["Line"], []).append(x)
    show = set(range(1, len(lines) + 1)) if not only else {i for ln in by for i in range(max(1, ln - 2), min(len(lines), ln + 2) + 1)}
    rows, prev = [], 0
    for i in sorted(show):
        if prev and i != prev + 1:
            rows.append('<div style="color:#56627d;padding:2px 10px">⋯</div>')
        iss = by.get(i)
        col = PRI_COLOR[min((x["Priority"] for x in iss), key=lambda s: PRI[s])] if iss else None
        bg = f"background:{col}22;border-left:3px solid {col};" if col else "border-left:3px solid transparent;"
        note = "".join(f'<div style="color:{PRI_COLOR[x["Priority"]]};font:600 12px/1.5 Inter,sans-serif;padding:2px 0 4px 54px">'
                       f'▲ {x["Priority"]} · {htmllib.escape(x["Weakness"])} → {htmllib.escape(x["Recommended improvement"][:150])}</div>' for x in iss or [])
        rows.append(f'<div style="{bg}white-space:pre-wrap;word-break:break-all;padding:1px 10px"><span style="color:#56627d;display:inline-block;'
                    f'width:44px;user-select:none">{i}</span>{htmllib.escape(lines[i - 1][:400]) or " "}</div>{note}')
        prev = i
    return (f'<div style="background:#0B1222;border:1px solid #1E2A44;border-radius:12px;max-height:620px;overflow:auto;'
            f'font:12.5px/1.6 ui-monospace,Menlo,Consolas,monospace;color:#D6DEEE;padding:8px 0">{"".join(rows) or "<div style=padding:10px>No line-level issues.</div>"}</div>')


def score_card(s, verdict, cats):
    col = "#2ED3A0" if s >= 85 else "#FFB020" if s >= 60 else "#FF5C7A"
    bars = "".join(f'<div style="display:flex;align-items:center;gap:10px;margin:7px 0"><span style="width:118px;color:#AFC0E0;font-size:13px">{c}</span>'
                   f'<div style="flex:1;height:8px;background:#1A2440;border-radius:6px;overflow:hidden"><div style="width:{v}%;height:100%;'
                   f'background:{"#2ED3A0" if v >= 85 else "#FFB020" if v >= 60 else "#FF5C7A"};border-radius:6px"></div></div>'
                   f'<span style="width:34px;text-align:right;color:#E7ECF6;font-size:13px">{v}</span></div>' for c, v in cats.items())
    return (f'<div style="display:flex;gap:28px;align-items:center;flex-wrap:wrap;background:#0F1730;border:1px solid #1E2A44;border-radius:16px;padding:22px">'
            f'<div style="position:relative;width:132px;height:132px;flex:none"><svg viewBox="0 0 36 36" style="width:132px;height:132px;transform:rotate(-90deg)">'
            f'<circle cx="18" cy="18" r="15.9" fill="none" stroke="#1A2440" stroke-width="3"/><circle cx="18" cy="18" r="15.9" fill="none" stroke="{col}" '
            f'stroke-width="3" stroke-linecap="round" stroke-dasharray="{s} 100"/></svg><div style="position:absolute;inset:0;display:flex;flex-direction:column;'
            f'align-items:center;justify-content:center"><div style="font:700 34px Inter,sans-serif;color:#E7ECF6">{s}</div><div style="font-size:12px;color:#8C98B3">/ 100</div></div></div>'
            f'<div style="flex:1;min-width:260px"><div style="display:inline-block;padding:6px 14px;border-radius:999px;background:{col}22;color:{col};'
            f'font:700 14px Inter,sans-serif;margin-bottom:8px">{verdict.upper()}</div>{bars}'
            f'<div style="color:#6B7A99;font-size:12px;margin-top:6px">Scored only on relevance, usefulness, crawlability, internal links and accessibility. '
            f'Optional tags are listed but never scored.</div></div></div>')


def _rec_block(x, th):
    rows = [("Existing element", x["Existing element"]), ("Identified weakness", x["Weakness"]),
            ("Recommended improvement", x["Recommended improvement"]), ("Implementation location", x["Implementation location"]),
            ("Reason / impact", x["Reason"])]
    html = "".join(f'<div style="display:grid;grid-template-columns:190px 1fr;gap:10px;padding:6px 0;border-bottom:1px solid #1A2440">'
                   f'<span style="color:#8C98B3;font-size:12.5px">{k}</span><span style="color:#E7ECF6;font-size:13.5px">{th.esc(str(v))}</span></div>'
                   for k, v in rows if v)
    st.markdown(html, unsafe_allow_html=True)
    if x["Exact replacement"]:
        st.markdown("**Exact replacement**")
        lang = "typescript" if "path:" in x["Exact replacement"] or "ng add" in x["Exact replacement"] else "html"
        st.code(x["Exact replacement"], language=lang, wrap_lines=True)


def checklist_md(r):
    items = [x for x in r["findings"] + r.get("ai_recs", []) if x["Priority"] in PENALTY]
    items.sort(key=lambda x: PRI[x["Priority"]])
    return "\n".join(f"- [ ] **{x['Priority']}** · {x['Implementation location'] or 'page'}: {x['Recommended improvement']}" for x in items)


def _key(x):
    return (x["Category"], re.sub(r"\d+", "#", x["Weakness"])[:80], re.sub(r"\s+", " ", x["Existing element"])[:60])


def validation(before, after):
    b = {_key(x): x for x in before if x["Priority"] in PENALTY and x["Scored"]}
    a = {_key(x): x for x in after if x["Priority"] in PENALTY and x["Scored"]}
    fixed = [b[k] for k in b if k not in a]
    still = [a[k] for k in a if k in b]
    new = [a[k] for k in a if k not in b]
    return fixed, still, new


def report_md(r):
    p, ai = r["p"], r.get("ai") or {}
    out = [f"# Page SEO review: {r['url'] or 'pasted page'}",
           f"{dt.datetime.now():%d %b %Y} · topic: {r['kw'] or '–'} · type: {r['ptype']} · score {r['score']}/100 ({r['verdict']})"]
    if ai.get("keywords"):
        k = ai["keywords"]
        out += ["## Keywords (no volumes or rankings are estimated)", f"- Primary: {k.get('primary', '')}",
                f"- Secondary: {', '.join(k.get('secondary', []))}", f"- Semantic: {', '.join(k.get('semantic', []))}"]
    if ai.get("intent"):
        out.append(f"## Search intent\n{ai['intent'].get('type', '')}: {ai['intent'].get('explanation', '')}")
    recs = [x for x in r["findings"] + r.get("ai_recs", []) if x["Priority"] in PENALTY]
    recs.sort(key=lambda x: PRI[x["Priority"]])
    out.append(f"## Recommendations ({len(recs)})")
    for i, x in enumerate(recs, 1):
        out.append(f"### {i}. [{x['Priority']}] {x['Weakness']}\n- Existing: {x['Existing element']}\n- Improvement: {x['Recommended improvement']}\n"
                   f"- Location: {x['Implementation location']}\n- Reason: {x['Reason']}" +
                   (f"\n\n```\n{x['Exact replacement']}\n```" if x["Exact replacement"] else ""))
    if ai.get("missing_topics"):
        out += ["## Missing topics", "\n".join(f"- {t.get('topic')}: {t.get('why')}" for t in ai["missing_topics"] if isinstance(t, dict))]
    for key, label in (("faqs_parents", "Parents' questions"), ("faqs_students", "Students' questions")):
        if ai.get(key):
            out += [f"## {label}", "\n\n".join(f"**{q.get('q')}**\n{q.get('a')}" for q in ai[key] if isinstance(q, dict))]
    out += ["## Implementation checklist", checklist_md(r)]
    if r.get("validation"):
        v = r["validation"]
        out += ["## Validation report", f"Score {r['score']} → {v['score']} · fixed {len(v['fixed'])} · still open {len(v['still'])} · new {len(v['new'])}"]
        out += [f"- Fixed: {x['Weakness']}" for x in v["fixed"]] + [f"- Still open: {x['Weakness']}" for x in v["still"]] + \
               [f"- New: {x['Weakness']}" for x in v["new"]]
    return "\n\n".join(out)


# ═══════════════════════════════════════ pipeline + UI ═══════════════════════════════════════
def other_pages(repo_ctx, url):
    """Titles/H1 of the site's other pages: from the repo routes and the last live Site Audit (evidence for cannibalisation)."""
    out, seen = [], set()
    for rt in (repo_ctx or {}).get("routes", []):
        if rt["redirect"] or rt["wildcard"] or ":" in rt["path"] or rt["lazy_children"]:
            continue
        path = "/" + rt["path"].strip("/")
        if path not in seen:
            seen.add(path)
            out.append({"path": path.rstrip("/") or "/", "title": rt.get("title", ""), "h1": ""})
    live = st.session_state.get("p2")
    if live:
        for pg in live.get("pages", []):
            d = pg.get("dom") or {}
            path = urlparse(pg["url"]).path.rstrip("/") or "/"
            h1 = next((h for l, h in d.get("headings", []) if l == 1), "")
            row = next((o for o in out if o["path"] == path), None)
            if row:
                row["title"] = row["title"] or d.get("title", "")
                row["h1"] = h1
            elif not pg.get("soft404"):
                out.append({"path": path, "title": d.get("title", ""), "h1": h1})
    return out


def analyse(kit, src, url, kw, ptype, use_ai, use_bench, use_repo, log, raw=""):
    src, formatted = prepare(src)
    template = is_template(src)
    p = parse(src)
    repo = None
    if use_repo:
        try:
            files = repo_files()
            if files:
                repo = repo_context(files, urlparse(url).path if url else "")
                log(f"Repository: route {'/' + repo['route']['path'] if repo['route'] else 'not matched'} · "
                    f"template {repo['template_path'] or 'not found'}")
                if template is False and not p["words"] and repo.get("template"):
                    src, formatted = prepare(repo["template"])
                    template, p = True, parse(src)
        except Exception as e:
            log(f"Repository not available: {str(e)[:140]}")
    kw = kw.strip() or detect_keyword(p)
    log(f"{len(p['words'])} words · {len(p['headings'])} headings · {len(p['links'])} links · {len(p['imgs'])} images · topic: {kw or 'none'}")
    bench = None
    if use_bench and kw:
        log("Reading top UK results for this topic…")
        bench = benchmark(kit, kw)
        log(f"Benchmark: {len(bench['pages'])} pages, median {bench['median']} words" if bench else "Benchmark: not reachable from this server")
    others = other_pages(repo, url)
    findings = run_checks(p, kw, ptype, template, url, repo, bench, others)
    evidence_checks(findings, p, raw, url, kw, others)
    findings.sort(key=lambda x: (PRI[x["Priority"]], list(CATS).index(x["Category"]) if x["Category"] in CATS else 9))
    s, verdict, cats = score(findings, template)
    ai = None
    if use_ai:
        log("Writing the content review…")
        try:
            ai = ai_review(kit, p, kw, ptype, url, bench, findings, repo, others)
        except Exception as e:
            log(f"AI review unavailable: {str(e)[:140]}")
    return {"src": src, "p": p, "kw": kw, "ptype": ptype, "url": url, "template": template, "formatted": formatted, "repo": repo,
            "bench": bench, "findings": findings, "ai": ai, "ai_recs": verify_ai(ai_to_findings(ai), p, src, kw, kit), "score": s, "verdict": verdict, "cats": cats}


def render(engine_ready, kit):
    th = kit.th
    S = st.session_state
    repo_ok = bool(_secret("GITHUB_TOKEN") and _secret("GITHUB_REPO")) or bool(S.get("p2c_files"))
    left, right = st.columns([4, 7], gap="large")
    with left:
        st.markdown('<div class="sx-label" style="margin:2px 0 8px">Page to review</div>', unsafe_allow_html=True)
        how = st.radio("Source", ["Page URL", "Paste HTML", "Upload .html"], horizontal=True, key="p5_how", label_visibility="collapsed")
        src, url = "", ""
        if how == "Page URL":
            url = st.text_input("Page URL", key="p5_url", placeholder="https://www.sehyog.co.uk/11plus-mock-test")
        elif how == "Paste HTML":
            src = st.text_area("HTML or Angular template", key="p5_html", height=240,
                               placeholder="Rendered HTML (DevTools → Elements → Copy outerHTML) or a component template")
            url = st.text_input("Page URL (used for the canonical, links and the repo route)", key="p5_url_opt")
        else:
            up = st.file_uploader("HTML file", type=["html", "htm"], key="p5_up")
            src = up.getvalue().decode("utf-8", "replace") if up else ""
            url = st.text_input("Page URL (optional)", key="p5_url_up")
        kw = st.text_input("Target topic / keyword (optional)", key="p5_kw", placeholder="e.g. 11 plus mock test Kent")
        ptype = st.selectbox("Page type", list(MIN_WORDS), key="p5_type")
        use_repo = st.checkbox("Use Angular source from GitHub", value=repo_ok, disabled=not repo_ok, key="p5_repo",
                               help="Maps the page to its route, component and template for exact file locations")
        c1, c2 = st.columns(2)
        use_ai = c1.checkbox("AI content review", value=engine_ready, disabled=not engine_ready, key="p5_ai")
        use_bench = c2.checkbox("Compare top UK results", value=True, key="p5_bench")
        go = st.button("Review page", type="primary", width="stretch", key="p5_go")
    with right:
        if go:
            with st.status("Reviewing the page…", expanded=True) as stat:
                try:
                    note, raw = "", ""
                    if how == "Page URL":
                        if not url.startswith("http"):
                            st.error("Enter a full URL starting with https://")
                            return
                        st.write("Fetching the page…")
                        src, raw, note = fetch_url(url)
                    if not src.strip() and not (use_repo and url):
                        st.error("Paste HTML or give a URL.")
                        return
                    r = analyse(kit, src or "<div></div>", url.strip(), kw, ptype, use_ai and engine_ready, use_bench, use_repo, st.write, raw)
                    r["note"] = note
                    S.p5 = r
                    stat.update(label=f"Done · {r['score']}/100 · {r['verdict']}", state="complete", expanded=False)
                except Exception as e:
                    stat.update(label="Review failed", state="error")
                    st.error(f"Could not review this page: {type(e).__name__}: {str(e)[:200]}")
                    return
        r = S.get("p5")
        if not r:
            st.markdown(th.card('<div style="color:#AFC0E0;line-height:1.7">Give a page URL (or paste its HTML). The review uses the rendered '
                                "page and, when GitHub is connected, the Angular route, component and template behind it. Every "
                                "recommendation shows the existing element, the weakness, the exact replacement code or copy, the file "
                                "to change, the priority and why it matters. It ends with a checklist and a validation re-check.</div>",
                                "Strict on-page SEO review"), unsafe_allow_html=True)
            return
        _results(kit, r, engine_ready)


def _results(kit, r, engine_ready):
    th = kit.th
    S = st.session_state
    if r.get("note"):
        st.info(r["note"])
    st.markdown(score_card(r["score"], r["verdict"], r["cats"]), unsafe_allow_html=True)
    tech = [x for x in r["findings"] if x["Priority"] in PENALTY]
    allrec = sorted(tech + r["ai_recs"], key=lambda x: PRI[x["Priority"]])
    info = [x for x in r["findings"] if x["Priority"] == "Info"]
    ai = r.get("ai") or {}
    repo = r.get("repo") or {}
    if repo.get("route"):
        st.caption(f"Angular source: {repo['route']['file']} · component {repo.get('ts_path') or '–'} · template {repo.get('template_path') or '–'}")

    top = [x for x in allrec if x["Priority"] in ("Critical", "High")][:6] or allrec[:4]
    if top:
        rows = "".join(f'<div style="display:grid;grid-template-columns:84px 1fr;gap:12px;padding:9px 0;border-bottom:1px solid #1A2440">'
                       f'<span style="color:{PRI_COLOR[x["Priority"]]};font:700 12px Inter,sans-serif;padding-top:2px">{x["Priority"].upper()}</span>'
                       f'<span><span style="color:#E7ECF6;font-size:14px">{th.esc(x["Recommended improvement"] or x["Weakness"])}</span><br>'
                       f'<span style="color:#8C98B3;font-size:12.5px">{th.esc(x["Implementation location"])}</span></span></div>' for x in top)
        st.markdown(th.card(rows, f"Fix these first · {len(allrec)} recommendations in total"), unsafe_allow_html=True)

    tabs = st.tabs(["All fixes", "Content & keywords", "Code view", "Fix pack & schema", "Checklist & validate", "Report"])
    with tabs[0]:
        c = Counter(x["Priority"] for x in allrec)
        pick = st.segmented_control("Priority", [k for k in ("Critical", "High", "Medium", "Low") if c.get(k)],
                                    selection_mode="multi", default=[k for k in ("Critical", "High", "Medium", "Low") if c.get(k)],
                                    key="p5_pri", format_func=lambda k: f"{k} ({c.get(k, 0)})")
        for x in allrec:
            if pick and x["Priority"] not in pick:
                continue
            tag = x.get("Element") or x["Category"]
            with st.expander(f"{x['Priority'].upper()} · {tag} · {x['Weakness'][:110]}"):
                _rec_block(x, th)
        if info:
            with st.expander(f"Not scored ({len(info)}): optional, no ranking effect"):
                for x in info:
                    _rec_block(x, th)
        passed = [x["Weakness"] for x in r["findings"] if x["Priority"] == "Pass"]
        if passed:
            st.markdown(th.card("".join(f'<div class="sx-check"><span>{th.esc(t)}</span><span class="d" style="color:#2ED3A0">pass</span></div>'
                                        for t in passed), "Already correct"), unsafe_allow_html=True)
    with tabs[1]:
        k = ai.get("keywords") or {}
        st.markdown(f"**Primary:** {k.get('primary') or r['kw'] or '–'}  \n**Secondary:** {', '.join(k.get('secondary', [])) or '–'}  \n"
                    f"**Semantic / related:** {', '.join(k.get('semantic', [])) or '–'}")
        if ai.get("intent"):
            st.markdown(f"**Search intent:** {ai['intent'].get('type', '')}. {ai['intent'].get('explanation', '')}")
        st.caption("No search volumes, competition or positions are shown: they can't be known without a rank-tracking data source.")
        t, d = best_title_desc(r["p"], ai, r["kw"], r.get("ai_recs"))
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Search snippet now**")
            st.markdown(serp_html(r["p"]["title"], r["p"]["desc"], r["url"]), unsafe_allow_html=True)
        with c2:
            if ai:
                st.markdown("**Recommended**")
                st.markdown(serp_html(t, d, r["url"]), unsafe_allow_html=True)
        if not ai:
            st.info("Turn on 'AI content review' for rewrites, outline, missing topics, FAQs, internal links and alt text.")
        else:
            if ai.get("outline"):
                st.markdown("**Recommended heading structure**")
                st.code("\n".join(f"{'  ' if o.get('tag') == 'H3' else ''}<{o.get('tag', 'H2').lower()}>{o.get('text', '')}</{o.get('tag', 'H2').lower()}>"
                                  f"   <!-- {o.get('covers', '')} -->" for o in ai["outline"] if isinstance(o, dict)), language="html", wrap_lines=True)
            if ai.get("intro"):
                st.markdown("**Rewritten introduction**")
                st.code(ai["intro"], language=None, wrap_lines=True)
            if ai.get("missing_topics"):
                st.markdown("**Missing topics**\n" + "\n".join(f"- **{x.get('topic')}**: {x.get('why')}" for x in ai["missing_topics"] if isinstance(x, dict)))
            for key, label in (("faqs_parents", "Questions parents ask"), ("faqs_students", "Questions students ask")):
                if ai.get(key):
                    with st.expander(label, expanded=False):
                        for q in ai[key]:
                            if isinstance(q, dict):
                                st.markdown(f"**{q.get('q')}**  \n{q.get('a')}")
            if ai.get("internal_links"):
                st.markdown("**Internal links to add**")
                st.dataframe(pd.DataFrame([l for l in ai["internal_links"] if isinstance(l, dict)]), hide_index=True, width="stretch")
            if ai.get("image_alts"):
                st.markdown("**Image ALT corrections**")
                st.dataframe(pd.DataFrame([l for l in ai["image_alts"] if isinstance(l, dict)]), hide_index=True, width="stretch")
        if r.get("bench"):
            st.markdown(f"**Top UK results** (median {r['bench']['median']} words; this page {len(r['p']['words'])})")
            st.dataframe(pd.DataFrame(r["bench"]["pages"]), hide_index=True, width="stretch")
    with tabs[2]:
        only = st.toggle("Only lines with issues", value=True, key="p5_only")
        st.markdown(code_view(r["src"], r["findings"], only), unsafe_allow_html=True)
        if r["formatted"]:
            st.caption("Minified HTML was formatted first; line numbers refer to this view.")
    with tabs[3]:
        pack = page_fix_pack(r, kit)
        if pack:
            st.markdown("**Fix pack for this page's Angular files**")
            c1, c2 = st.columns(2)
            c1.download_button("Download fixed files (ZIP)", pack["zip"], "page-seo-fix.zip", "application/zip", type="primary", width="stretch")
            c2.download_button("Download .patch", pack["patch"], "page-seo.patch", "text/x-diff", width="stretch")
            st.markdown("\n".join(f"- {x}" for x in pack["notes"]))
            st.code(pack["patch"][:12000], language="diff")
            st.caption("Applied automatically only where it is safe. Content rewrites stay in Content & keywords for you to place.")
        elif repo.get("route"):
            st.caption("No safe automatic edits for this page's files; apply the recommendations manually.")
        else:
            st.caption("Connect GitHub and give the page URL to get a fix pack for this page's route and template.")
        if repo.get("template"):
            with st.expander(f"Source template: {repo.get('template_path')}"):
                st.code(repo["template"][:20000], language="html", line_numbers=True)
        head, ng = fixed_head(r["p"], ai, r["kw"], r["url"], kit, repo, r.get("ai_recs"))
        st.markdown("**Angular route** (applied by SeoService)")
        st.code(ng, language="typescript")
        st.markdown("**HTML <head>**")
        st.code(head, language="html")
        existing = [n for n, _ in r["p"]["ld"] if isinstance(n, dict) and not n.get("_error")]
        if existing:
            with st.expander("Existing JSON-LD"):
                st.code(json.dumps(existing, indent=2, ensure_ascii=False)[:4000], language="json")
        st.markdown("**Corrected JSON-LD**")
        st.code('<script type="application/ld+json">\n' + json.dumps(schema_block(r["p"], ai, r["kw"], r["ptype"], r["url"], kit), indent=2,
                                                                  ensure_ascii=False) + "\n</script>", language="html")
        st.caption("Must match visible content. Replace any [PLACEHOLDER], then test at search.google.com/test/rich-results.")
    with tabs[4]:
        md = checklist_md(r)
        st.markdown(md or "Nothing to do.")
        st.download_button("Download checklist", md, "seo-checklist.md", "text/markdown", key="p5_cl")
        st.divider()
        st.markdown("**Validate after the changes**")
        mode = st.radio("Updated version", ["Re-fetch the URL", "Paste updated HTML", "Re-read GitHub"], horizontal=True, key="p5_vmode")
        new_src = st.text_area("Updated HTML", key="p5_vsrc", height=150) if mode == "Paste updated HTML" else ""
        raw2 = ""
        if st.button("Validate updated code", key="p5_vgo"):
            with st.spinner("Re-checking…"):
                try:
                    if mode == "Re-read GitHub":
                        S.pop("p2c_files", None)
                    if mode == "Re-fetch the URL":
                        if not r["url"]:
                            st.error("No URL in the first review.")
                            return
                        new_src, raw2, _ = fetch_url(r["url"])
                    src2 = new_src or (r["src"] if mode == "Re-read GitHub" else "")
                    r2 = analyse(kit, src2 or "<div></div>", r["url"], r["kw"], r["ptype"], False, False, bool(r.get("repo")), lambda *_: None,
                                 raw2 if mode == "Re-fetch the URL" else "")
                    fixed, still, new = validation(r["findings"], r2["findings"])
                    r["validation"] = {"score": r2["score"], "verdict": r2["verdict"], "fixed": fixed, "still": still, "new": new}
                except Exception as e:
                    st.error(f"Validation failed: {e}")
        v = r.get("validation")
        if v:
            st.markdown(th.kpis([(f"{r['score']} → {v['score']}", v["verdict"], "ok" if v["score"] >= 85 else "warn"),
                                 (len(v["fixed"]), "Fixed", "ok"), (len(v["still"]), "Still open", "warn" if v["still"] else "ok"),
                                 (len(v["new"]), "New", "warn" if v["new"] else "ok")]), unsafe_allow_html=True)
            for label, rows in (("Fixed", v["fixed"]), ("Still open", v["still"]), ("New", v["new"])):
                if rows:
                    st.markdown(f"**{label}**")
                    st.dataframe(pd.DataFrame([{"Priority": x["Priority"], "Weakness": x["Weakness"], "Location": x["Implementation location"]}
                                               for x in rows]), hide_index=True, width="stretch")
    with tabs[5]:
        md = report_md(r)
        c1, c2 = st.columns(2)
        try:
            c1.download_button("Download PDF", kit.pdf.build_pdf(md, {"meta_title": "Page SEO review", "slug": "page-seo-review"}),
                               "sehyog-page-review.pdf", "application/pdf", type="primary", width="stretch")
        except Exception:
            pass
        c2.download_button("Download Markdown", md, "sehyog-page-review.md", "text/markdown", width="stretch")
        st.markdown(md)

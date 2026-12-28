"""Panel 5 · Page SEO Checker.

Paste any page's HTML (full page, rendered HTML or an Angular template), upload a file, or give a URL. The checker
scores the page across 8 areas, highlights every problem on its line in the code, explains why it matters, gives the
exact fix (with corrected code), and adds AI content suggestions: titles, meta descriptions, H1, a full outline,
content gaps against top UK results, FAQs, internal links, intro rewrite and ready JSON-LD.
"""
import concurrent.futures as cf
import datetime as dt
import html as htmllib
import json
import re
from collections import Counter
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup, Comment

PANEL = {"id": "report", "phase": 5, "title": "Page Checker", "subtitle": "On-page SEO check for any page"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
SEV = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Pass": 4}
SEV_COLOR = {"Critical": "#FF5C7A", "High": "#FFB020", "Medium": "#5B9BFF", "Low": "#8C98B3", "Pass": "#2ED3A0"}
PENALTY = {"Critical": 45, "High": 22, "Medium": 10, "Low": 4}
CATS = {"Title & meta": 18, "Headings": 10, "Content": 24, "Keywords": 10, "Links": 10, "Images": 8,
        "Technical": 12, "Schema & social": 8}
STOP = set("""a an and are as at be by for from has have how i in is it its of on or our that the this to was we what
when where which who why will with you your can do does not more most into than then them they their there these those
about also all any but each get just like may new one only out over so some such up us use very well would per via own
sehyog academy""".split())
GENERIC_ANCHOR = re.compile(r"^(click here|here|read more|more|learn more|this|link|go|details|view|see more|know more)$", re.I)
CTA_WORDS = re.compile(r"\b(book|enrol|enroll|register|sign up|join|start|try|call|contact|get started|apply|download|"
                       r"free (trial|demo|assessment|consultation)|whatsapp)\b", re.I)
TRUST_WORDS = re.compile(r"\b(review|testimonial|rated|stars?|trustpilot|qualified|experienced|dbs|accredited|years of|"
                         r"success rate|students? (passed|helped)|parents say|case stud)", re.I)


# ═══════════════════════════════════════ input ═══════════════════════════════════════
def fetch_url(url):
    """Raw HTML, plus the rendered HTML from Chrome when the page is a JavaScript app and a browser is available."""
    r = requests.get(url, headers=UA, timeout=20)
    raw = r.text
    words = len(BeautifulSoup(raw, "html.parser").get_text(" ", strip=True).split())
    note = ""
    if words < 150:
        try:
            import panel2_audit as p2
            ok, _ = p2.browser_available()
            if ok:
                rd = p2.Renderer()
                try:
                    res = rd.render(url)
                    if res.get("ok"):
                        return res["html"], f"Rendered with Chrome (raw HTML had only {words} words: the page is built by JavaScript)."
                finally:
                    rd.close()
        except Exception:
            pass
        note = f"The raw HTML has only {words} words (JavaScript app). Paste the rendered HTML (DevTools → Elements → Copy outerHTML) for a full content check."
    return raw, note


def prepare(src):
    """Format minified HTML so line numbers are useful. Returns (source, was_formatted)."""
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


def _tag_html(el, n=160):
    s = str(el)
    s = s[: s.find(">") + 1] if el.name not in ("title", "h1", "h2", "h3", "a", "button") else s
    return re.sub(r"\s+", " ", s)[:n]


def parse(src):
    soup = BeautifulSoup(src, "html.parser")
    for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
        c.extract()
    head = soup.head or soup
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
    paras = [_txt(p) for p in main.find_all("p") if len(_txt(p).split()) >= 5]
    return {
        "soup": soup, "head": head, "title_el": title_el, "title": _txt(title_el), "desc_el": md,
        "desc": (md.get("content") or "").strip() if md else "",
        "headings": [(int(h.name[1]), _txt(h), _line(h), h) for h in soup.find_all(re.compile(r"^h[1-6]$"))],
        "text": text, "words": re.findall(r"[A-Za-z0-9][A-Za-z0-9'+\-]*", text), "paras": paras,
        "imgs": soup.find_all("img"), "links": soup.find_all("a"), "ld": ld,
        "lists": len(main.find_all(["ul", "ol"])), "tables": len(main.find_all("table")),
    }


def detect_keyword(p):
    """Most important 2–3 word phrase, weighted towards the title and H1."""
    def grams(s, n):
        w = [x.lower() for x in re.findall(r"[A-Za-z0-9+]+", s)]
        return [" ".join(w[i:i + n]) for i in range(len(w) - n + 1)
                if w[i] not in STOP and w[i + n - 1] not in STOP]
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


# ═══════════════════════════════════════ checks ═══════════════════════════════════════
class Findings(list):
    def add(self, sev, cat, title, why, fix, line="", snippet="", code=""):
        self.append({"Severity": sev, "Category": cat, "Issue": title, "Line": line, "Snippet": snippet,
                     "Why it matters": why, "Fix": fix, "Code": code})

    def ok(self, cat, title):
        self.append({"Severity": "Pass", "Category": cat, "Issue": title, "Line": "", "Snippet": "",
                     "Why it matters": "", "Fix": "", "Code": ""})


def _has_kw(s, kw):
    if not kw:
        return False
    s = s.lower()
    if kw.lower() in s:
        return True
    parts = [w for w in re.findall(r"[a-z0-9+]+", kw.lower()) if w not in STOP]
    return bool(parts) and all(w in s for w in parts)


def _syll(w):
    w = w.lower()
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups) - (1 if w.endswith("e") and len(groups) > 1 else 0)
    return max(1, n)


def readability(text):
    sents = [s for s in re.split(r"(?<=[.!?])\s+", text) if len(s.split()) >= 3]
    words = re.findall(r"[A-Za-z']+", text)
    if not sents or not words:
        return 0, 0, []
    syl = sum(_syll(w) for w in words)
    flesch = 206.835 - 1.015 * (len(words) / len(sents)) - 84.6 * (syl / len(words))
    long_s = [s for s in sents if len(s.split()) > 30]
    return round(flesch), round(len(words) / len(sents), 1), long_s


def run_checks(p, src, kw, ptype, template, url, bench=None):
    f = Findings()
    title, desc = p["title"], p["desc"]
    h1s = [h for h in p["headings"] if h[0] == 1]
    nwords = len(p["words"])
    site_host = urlparse(url).netloc if url else "sehyog.co.uk"
    min_words = {"Course / service page": 800, "Blog / guide": 1200, "Location page": 700, "Homepage": 600,
                 "Landing page": 500, "Other": 500}.get(ptype, 600)

    # ── Title & meta ──
    if not template:
        if not title:
            f.add("Critical", "Title & meta", "Missing <title>", "The title is the blue link in Google and the strongest on-page signal.",
                  "Add a unique 50–60 character title with the main keyword first.", code=f"<title>{kw.title() if kw else 'Main keyword'} | Sehyog Academy</title>")
        else:
            ln, tl = _line(p["title_el"]), len(title)
            if tl < 30:
                f.add("High", "Title & meta", f"Title too short ({tl} chars)", "Short titles waste the space Google gives you and rarely include the keyword plus a reason to click.",
                      "Write 50–60 characters: keyword first, benefit, brand.", ln, _tag_html(p["title_el"]))
            elif tl > 60:
                f.add("Medium", "Title & meta", f"Title too long ({tl} chars)", "Google cuts titles at about 580 px (≈60 characters); the end is hidden.",
                      "Cut to 50–60 characters and keep the keyword at the start.", ln, _tag_html(p["title_el"]))
            else:
                f.ok("Title & meta", f"Title length is good ({tl} chars)")
            if kw and not _has_kw(title, kw):
                f.add("High", "Title & meta", "Main keyword not in the title", f"Searchers scan for '{kw}'; the title is the strongest relevance signal.",
                      f"Put '{kw}' at the start of the title.", ln, _tag_html(p["title_el"]))
            elif kw and title.lower().find(kw.lower().split()[0]) > 25:
                f.add("Low", "Title & meta", "Keyword is late in the title", "Words at the start carry more weight and survive truncation.",
                      "Move the keyword to the first 3–4 words.", ln, _tag_html(p["title_el"]))
            if "sehyog" not in title.lower():
                f.add("Low", "Title & meta", "Brand missing from the title", "Brand in the title builds recognition and click-through.",
                      "End the title with ' | Sehyog Academy' if it fits in 60 characters.", ln, _tag_html(p["title_el"]))
            if h1s and title.strip().lower() == h1s[0][1].strip().lower() and tl < 40:
                f.add("Low", "Title & meta", "Title is identical to the H1", "A distinct title lets you target a second keyword variation.",
                      "Keep the H1 for the reader and make the title more search-focused.", ln)
        if not desc:
            f.add("High", "Title & meta", "Missing meta description", "Without it Google picks random text; a good description raises clicks.",
                  "Add 140–158 characters: who it is for, the benefit, a call to action.",
                  code='<meta name="description" content="…140–158 characters with the keyword and a call to action…">')
        else:
            dl, ln = len(desc), _line(p["desc_el"])
            if dl < 120:
                f.add("Medium", "Title & meta", f"Meta description too short ({dl} chars)", "Unused space in the snippet means fewer reasons to click.",
                      "Expand to 140–158 characters with a benefit and a call to action.", ln, _tag_html(p["desc_el"]))
            elif dl > 160:
                f.add("Low", "Title & meta", f"Meta description too long ({dl} chars)", "Google cuts it at about 920 px (≈158 characters).",
                      "Cut to 140–158 characters.", ln, _tag_html(p["desc_el"]))
            else:
                f.ok("Title & meta", f"Meta description length is good ({dl} chars)")
            if kw and not _has_kw(desc, kw):
                f.add("Medium", "Title & meta", "Keyword not in the meta description", "Google bolds matching words in the snippet, which draws the eye.",
                      f"Include '{kw}' naturally in the description.", ln, _tag_html(p["desc_el"]))
            if not CTA_WORDS.search(desc):
                f.add("Low", "Title & meta", "No call to action in the meta description", "A clear next step (book, try, download) lifts click-through.",
                      "End with an action, e.g. 'Book a free assessment today.'", ln)

    fragment = template and nwords < 150
    # ── Headings ──
    if not h1s and fragment:
        pass
    elif not h1s:
        f.add("High", "Headings", "No <h1>", "The H1 tells Google and readers what the page is about.",
              "Add exactly one H1 that contains the main keyword.", code=f"<h1>{kw.title() if kw else 'Main topic of the page'}</h1>")
    else:
        if len(h1s) > 1:
            for h in h1s[1:]:
                f.add("Medium", "Headings", "Extra <h1> on the page", "Several H1s dilute the main topic.",
                      "Keep one H1; change this one to <h2>.", h[2], _tag_html(h[3]), code=f"<h2>{htmllib.escape(h[1])}</h2>")
        h = h1s[0]
        if kw and not _has_kw(h[1], kw):
            f.add("High", "Headings", "Main keyword not in the H1", "The H1 is the second strongest relevance signal after the title.",
                  f"Rewrite the H1 to include '{kw}'.", h[2], _tag_html(h[3]))
        if len(h[1]) > 70:
            f.add("Low", "Headings", f"H1 is long ({len(h[1])} chars)", "Short, specific H1s are clearer for readers and search.",
                  "Aim for 20–70 characters.", h[2], _tag_html(h[3]))
        if not (kw and not _has_kw(h[1], kw)) and len(h1s) == 1:
            f.ok("Headings", "One H1 with the keyword")
    levels = [x[0] for x in p["headings"]]
    for (a, b) in zip(p["headings"], p["headings"][1:]):
        if b[0] > a[0] + 1:
            f.add("Low", "Headings", f"Heading level skipped (H{a[0]} → H{b[0]})", "A logical outline helps Google understand sections and builds rich results.",
                  f"Change it to H{a[0] + 1} (style with CSS, not the tag).", b[2], _tag_html(b[3]))
            break
    for h in p["headings"]:
        if not h[1]:
            f.add("Low", "Headings", "Empty heading tag", "Empty headings confuse screen readers and the page outline.",
                  "Remove it or add text.", h[2], _tag_html(h[3]))
    h2s = [h for h in p["headings"] if h[0] == 2]
    if nwords > 300 and len(h2s) < max(2, nwords // 350):
        f.add("Medium", "Headings", f"Too few H2 sections ({len(h2s)} for {nwords} words)", "Sections let Google match more searches and show jump links.",
              f"Use about one H2 every 250–350 words (≈{max(2, nwords // 300)} here). See the suggested outline.")
    if kw and h2s and not any(_has_kw(h[1], kw) or any(w in h[1].lower() for w in kw.lower().split() if w not in STOP) for h in h2s):
        f.add("Low", "Headings", "No H2 relates to the main keyword", "Subheadings with keyword variations widen the searches you rank for.",
              "Work the keyword or a close variation into 1–2 H2s.")
    q_heads = [h for h in p["headings"] if h[1].endswith("?")]
    if 2 <= len(q_heads) and not any(n.get("@type") == "FAQPage" for n, _ in p["ld"]):
        f.add("Medium", "Schema & social", f"{len(q_heads)} question headings without FAQPage schema",
              "FAQ schema helps AI answers and Google understand the Q&A.", "Add FAQPage JSON-LD (generated in the Schema tab).", q_heads[0][2])

    # ── Content ──
    if fragment:
        pass
    elif nwords < min_words * 0.5:
        f.add("Critical" if nwords < 200 else "High", "Content", f"Thin content ({nwords} words)",
              f"Pages ranking for competitive UK education terms usually have {min_words}+ useful words.",
              f"Expand to at least {min_words} words using the suggested outline and content gaps.")
    elif nwords < min_words:
        f.add("Medium", "Content", f"Content could be deeper ({nwords} words)", f"For a {ptype.lower()} aim for about {min_words}+ words.",
              "Add the missing sections from the suggested outline.")
    else:
        f.ok("Content", f"Content length is good ({nwords} words)")
    if bench and bench.get("median"):
        med = bench["median"]
        if nwords < 0.7 * med:
            f.add("High", "Content", f"Shorter than top-ranking pages ({nwords} vs ≈{med} words)",
                  "The pages already ranking cover the topic in more depth.", f"Reach about {int(med * 0.9)}–{int(med * 1.2)} words; cover the gaps listed in Content suggestions.")
    flesch, avg_s, long_s = readability(p["text"])
    if p["text"] and not fragment:
        if flesch < 50:
            f.add("Medium", "Content", f"Hard to read (Flesch {flesch})", "Parents and students skim; dense text raises bounce rate.",
                  "Use shorter sentences (15–20 words), everyday words and more lists.")
        elif flesch >= 60:
            f.ok("Content", f"Easy to read (Flesch {flesch})")
        if len(long_s) >= 3:
            f.add("Low", "Content", f"{len(long_s)} sentences over 30 words", "Long sentences are hard to scan on mobile.",
                  "Split them. Example: " + long_s[0][:140] + "…")
    long_p = [x for x in p["paras"] if len(x.split()) > 120]
    if long_p:
        f.add("Low", "Content", f"{len(long_p)} paragraph(s) over 120 words", "Walls of text on mobile push readers away.",
              "Keep paragraphs to 2–4 sentences.")
    if nwords > 400 and p["lists"] == 0:
        f.add("Low", "Content", "No bullet or numbered lists", "Lists are easy to scan and often become featured snippets.",
              "Turn steps, benefits or dates into a list.")
    if not fragment and not CTA_WORDS.search(p["text"]):
        f.add("High", "Content", "No clear call to action", "Visitors need a next step (book, enrol, free assessment) or they leave.",
              "Add a CTA after the intro and at the end, e.g. 'Book a free 11+ assessment'.")
    if not fragment and not TRUST_WORDS.search(p["text"]):
        f.add("Medium", "Content", "No trust signals (reviews, results, tutor credentials)", "Google's quality guidelines (E-E-A-T) and parents both look for proof.",
              "Add 2–3 testimonials, pass rates or tutor qualifications.")
    if ptype == "Blog / guide" and not re.search(r"\b(by|author|written by|reviewed by|updated|published)\b", p["text"][:1500], re.I):
        f.add("Medium", "Content", "No author or date", "Guides need a named, qualified author and a date to show expertise and freshness.",
              "Add 'Written by [tutor name], [qualification] · Updated [month year]'.")
    if not re.search(r"(\+44|0\d{3,4}[\s]?\d{3}|@sehyog|whatsapp)", p["text"], re.I) and ptype in ("Course / service page", "Location page", "Homepage", "Landing page"):
        f.add("Low", "Content", "No contact details on the page", "Contact details build trust and support local search.",
              "Show phone/WhatsApp and email near the CTA.")

    # ── Keywords ──
    if fragment:
        pass
    elif kw:
        wl = " ".join(w.lower() for w in p["words"])
        cnt = len(re.findall(re.escape(kw.lower()), wl))
        dens = round(100 * cnt * len(kw.split()) / max(1, nwords), 2)
        first = " ".join(p["words"][:100]).lower()
        if not _has_kw(first, kw):
            f.add("Medium", "Keywords", "Keyword not in the first 100 words", "Early mentions confirm the topic to Google and the reader.",
                  f"Use '{kw}' in the first paragraph.")
        else:
            f.ok("Keywords", "Keyword appears in the first 100 words")
        if cnt == 0:
            f.add("High", "Keywords", "Exact keyword never used in the text", f"The body never says '{kw}'.", "Use it 3–6 times naturally, plus variations.")
        elif dens > 3 and nwords > 300:
            f.add("High" if dens > 5 else "Medium", "Keywords", f"Keyword stuffing ({dens}% density, {cnt}×)",
                  "Over-use reads badly and can be treated as spam by Google.",
                  "Bring it under 2.5%: replace some repeats with synonyms and related phrases (see Content suggestions).")
        else:
            f.ok("Keywords", f"Keyword used {cnt}× ({dens}% density)")
        if url and kw and not any(w in urlparse(url).path.lower() for w in kw.lower().split() if w not in STOP and len(w) > 2):
            f.add("Low", "Keywords", "Keyword not in the URL", "A descriptive URL is a small ranking and click signal.",
                  f"Use a short hyphenated slug like /{re.sub(r'[^a-z0-9]+', '-', kw.lower()).strip('-')}.")
    else:
        f.add("Medium", "Keywords", "No main keyword found", "Without a clear focus keyword the page competes for nothing.",
              "Enter the target keyword above and align title, H1 and intro to it.")

    # ── Links ──
    internal, external, generic = [], [], []
    for a in p["links"]:
        href = (a.get("href") or a.get("routerlink") or a.get("ng-reflect-router-link") or "").strip()
        text = _txt(a) or a.get("aria-label", "") or (a.find("img").get("alt", "") if a.find("img") else "")
        if not href:
            continue
        if href.startswith(("mailto:", "tel:")):
            continue
        if href in ("#", "javascript:void(0)", "javascript:;") or href.startswith("javascript:"):
            f.add("Medium", "Links", "Dead link (href=\"#\" or javascript:)", "Google can't follow it and users get nothing.",
                  "Point it to a real URL with routerLink or href.", _line(a), _tag_html(a))
            continue
        host = urlparse(urljoin("https://" + site_host + "/", href)).netloc
        (internal if (host.endswith(site_host.replace("www.", "")) or href.startswith("/") or not host) else external).append(a)
        if GENERIC_ANCHOR.match(text.strip()):
            generic.append(a)
        if a.get("target") == "_blank" and "noopener" not in " ".join(a.get("rel", [])):
            f.add("Low", "Links", "target=_blank without rel=noopener", "Security and performance risk.", 'Add rel="noopener".', _line(a), _tag_html(a))
        if (host.endswith(site_host.replace("www.", "")) or href.startswith("/")) and "nofollow" in " ".join(a.get("rel", [])):
            f.add("Medium", "Links", "Internal link set to nofollow", "It stops link value flowing to your own page.", "Remove rel=nofollow.", _line(a), _tag_html(a))
        if not text.strip():
            f.add("Medium", "Links", "Link with no text", "Google and screen readers can't tell where it goes.", "Add link text or aria-label.", _line(a), _tag_html(a))
    for a in generic[:5]:
        f.add("Low", "Links", f"Generic anchor text: '{_txt(a)}'", "Anchor text tells Google what the target page is about.",
              "Describe the target, e.g. 'see our 11+ mock exam dates'.", _line(a), _tag_html(a))
    for el in p["soup"].find_all(attrs={"routerlink": True}):
        if el.name != "a":
            f.add("High", "Links", f"routerLink on <{el.name}> (Google can't follow)", "Only <a href> links are crawled; this page link is invisible to Google.",
                  f"Use <a routerLink=\"{el.get('routerlink')}\"> instead of <{el.name}>.", _line(el), _tag_html(el))
    for el in p["soup"].find_all(attrs={"(click)": re.compile(r"navigate|location|window\.open")}):
        if el.name != "a":
            f.add("High", "Links", "Navigation via (click) handler", "Google can't follow click handlers.", "Replace with <a routerLink>.", _line(el), _tag_html(el))
    if nwords > 300:
        if len(internal) < 3:
            f.add("Medium", "Links", f"Only {len(internal)} internal link(s) in the content", "Internal links spread authority and keep visitors on the site.",
                  "Add 3–6 contextual links to related Sehyog pages (suggested in Content suggestions).")
        else:
            f.ok("Links", f"{len(internal)} internal links")
        if not external and ptype == "Blog / guide":
            f.add("Low", "Links", "No external source cited", "Citing official sources (GOV.UK, exam boards, schools) supports trust.",
                  "Link 1–2 authoritative sources.")

    # ── Images ──
    no_alt = [i for i in p["imgs"] if i.get("alt") is None and not i.get("[alt]") and not i.get("[attr.alt]")]
    for i in no_alt[:8]:
        src_ = (i.get("src") or i.get("ngsrc") or i.get("data-src") or "").split("/")[-1][:50]
        f.add("Medium", "Images", "Image without alt text", "Alt text is how Google Images and screen readers understand the picture.",
              "Describe the image in 5–12 words; use alt=\"\" only for decoration.", _line(i), _tag_html(i),
              code=re.sub(r"<img", '<img alt="DESCRIBE: e.g. Year 5 student practising 11+ maths"', _tag_html(i, 300), count=1))
    if len(no_alt) > 8:
        f.add("Medium", "Images", f"…and {len(no_alt) - 8} more images without alt", "", "Same fix.")
    no_size = [i for i in p["imgs"] if not (i.get("width") and i.get("height")) and not i.get("fill")]
    if len(no_size) >= 2:
        f.add("Low", "Images", f"{len(no_size)} images without width/height", "Missing sizes cause layout shift (CLS, a Core Web Vital).",
              "Set width and height, or use NgOptimizedImage (ngSrc).", _line(no_size[0]), _tag_html(no_size[0]))
    lazy = [i for i in p["imgs"][2:] if i.get("loading") != "lazy" and not i.get("ngsrc")]
    if len(lazy) >= 3:
        f.add("Low", "Images", f"{len(lazy)} below-the-fold images not lazy-loaded", "Loading every image upfront slows the first view.",
              'Add loading="lazy" to images below the first screen.')
    old = [i for i in p["imgs"] if re.search(r"\.(png|jpe?g|gif)(\?|$)", i.get("src") or "", re.I)]
    if len(old) >= 3:
        f.add("Low", "Images", f"{len(old)} images in PNG/JPG", "WebP/AVIF are 25–50% smaller.", "Convert to WebP or AVIF.")
    bad_names = [i for i in p["imgs"] if re.search(r"/(img|image|photo|screenshot|untitled|copy of|pexels-photo|\d{6,})[^/]*$", (i.get("src") or "").lower())]
    if bad_names:
        f.add("Low", "Images", f"{len(bad_names)} image file names aren't descriptive", "File names are a small Google Images signal.",
              "Rename like 11-plus-mock-exam-kent.webp.", _line(bad_names[0]), _tag_html(bad_names[0]))
    if p["imgs"] and not no_alt:
        f.ok("Images", "All images have alt text")

    # ── Technical ──
    soup = p["soup"]
    if not template:
        can = soup.find("link", rel=lambda v: v and "canonical" in v)
        if not can:
            f.add("High", "Technical", "No canonical tag", "Without it, URL variants (with/without slash, parameters) split ranking signals.",
                  "Add a self-referencing canonical.", code=f'<link rel="canonical" href="{url or "https://www.sehyog.co.uk/page-url"}">')
        elif url and can.get("href", "").rstrip("/") != url.rstrip("/"):
            f.add("Medium", "Technical", "Canonical points to a different URL", f"canonical = {can.get('href')}", "Use this page's own URL unless it's a duplicate.",
                  _line(can), _tag_html(can))
        else:
            f.ok("Technical", "Canonical tag present")
        rob = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
        if rob and "noindex" in (rob.get("content") or "").lower():
            f.add("Critical", "Technical", "Page is set to noindex", "Google will drop this page from search.", "Remove noindex if the page should rank.",
                  _line(rob), _tag_html(rob))
        if not soup.find("meta", attrs={"name": "viewport"}):
            f.add("High", "Technical", "No viewport meta", "Google indexes the mobile version; without it the page isn't mobile-friendly.",
                  '<meta name="viewport" content="width=device-width, initial-scale=1">')
        html_el = soup.find("html")
        if html_el is not None and not html_el.get("lang"):
            f.add("Medium", "Technical", "No lang on <html>", "Tells Google the language and region.", 'Use <html lang="en-GB">.', _line(html_el), _tag_html(html_el))
        if not soup.find("meta", charset=True) and not soup.find("meta", attrs={"http-equiv": re.compile("content-type", re.I)}):
            f.add("Low", "Technical", "No charset declared", "Avoids broken characters (£, ’).", '<meta charset="utf-8">')
        heavy = [s for s in soup.head.find_all("script", src=True) if not s.get("defer") and not s.get("async") and s.get("type") != "module"] if soup.head else []
        if heavy:
            f.add("Low", "Technical", f"{len(heavy)} render-blocking script(s) in <head>", "They delay the first paint (LCP).", "Add defer or async.",
                  _line(heavy[0]), _tag_html(heavy[0]))
        app_root = soup.find(re.compile(r"^app-root$"))
        if app_root is not None and len(_txt(app_root).split()) < 30:
            f.add("Critical", "Technical", "Content is built by JavaScript (empty <app-root>)", "Google sees an empty page first; AI crawlers often never see the content.",
                  "Enable Angular SSR/prerendering (ng add @angular/ssr).", _line(app_root), _tag_html(app_root))
    inline_css = sum(len(s.get_text()) for s in soup.find_all("style"))
    if inline_css > 50_000:
        f.add("Low", "Technical", f"{inline_css // 1024} KB of inline CSS", "Large inline styles slow every page.", "Move to a cached stylesheet.")
    for b in soup.find_all(["input", "select", "textarea"]):
        if b.get("type") in ("hidden", "submit", "button"):
            continue
        idv = b.get("id")
        if not (b.get("aria-label") or b.get("placeholder") or (idv and soup.find("label", attrs={"for": idv})) or b.find_parent("label")):
            f.add("Low", "Technical", "Form field without a label", "Accessibility (and Lighthouse score).", "Add a <label> or aria-label.", _line(b), _tag_html(b))
            break

    # ── Schema & social ──
    types = [n.get("@type") for n, _ in p["ld"] if isinstance(n, dict)]
    flat = [t for x in types for t in (x if isinstance(x, list) else [x]) if t]
    if any(n.get("_error") for n, _ in p["ld"]):
        f.add("High", "Schema & social", "Invalid JSON-LD", "Broken structured data is ignored.", "Validate at validator.schema.org.")
    want = {"Course / service page": "Course", "Blog / guide": "Article", "Location page": "EducationalOrganization",
            "Homepage": "EducationalOrganization", "Landing page": "Course"}.get(ptype)
    if not flat and not template:
        f.add("Medium", "Schema & social", "No structured data (JSON-LD)", "Schema helps Google and AI assistants understand the page and can show rich results.",
              f"Add {want or 'relevant'} schema (ready in the Schema tab).")
    for n, ln in p["ld"]:
        t = n.get("@type") if isinstance(n, dict) else None
        t = t[0] if isinstance(t, list) else t
        need = {"FAQPage": ["mainEntity"], "Course": ["name", "description", "provider"], "Article": ["headline", "author", "datePublished"],
                "EducationalOrganization": ["name", "url", "logo"], "Organization": ["name", "url", "logo"],
                "BreadcrumbList": ["itemListElement"], "LocalBusiness": ["name", "address", "telephone"]}.get(t, [])
        miss = [k for k in need if not n.get(k)]
        if miss:
            f.add("Medium", "Schema & social", f"{t} schema incomplete", f"Missing or empty: {', '.join(miss)}. Incomplete schema is ignored for rich results.",
                  f"Fill in {', '.join(miss)} (complete version in the Schema tab).", ln)
    if not flat:
        pass
    elif want and want not in flat and not (want == "EducationalOrganization" and "Organization" in flat):
        f.add("Medium", "Schema & social", f"No {want} schema", f"Found: {', '.join(map(str, flat))}.", f"Add {want} JSON-LD (Schema tab).")
    else:
        f.ok("Schema & social", f"Structured data: {', '.join(map(str, flat))}")
    if not template:
        og = {m.get("property"): m.get("content") for m in soup.find_all("meta", property=re.compile(r"^og:"))}
        missing = [k for k in ("og:title", "og:description", "og:image", "og:url") if not og.get(k)]
        if missing:
            f.add("Low", "Schema & social", f"Open Graph missing: {', '.join(missing)}", "Controls the preview on WhatsApp, Facebook and LinkedIn shares.",
                  "Add the tags (Fixed head tab).")
        if not soup.find("meta", attrs={"name": "twitter:card"}):
            f.add("Low", "Schema & social", "No twitter:card", "Large previews on X/Twitter.", '<meta name="twitter:card" content="summary_large_image">')
    f.sort(key=lambda x: (SEV[x["Severity"]], list(CATS).index(x["Category"])))
    return f


def score(findings, template):
    cats = {}
    for c in CATS:
        if template and c in ("Technical",):
            continue
        pen = sum(PENALTY.get(x["Severity"], 0) for x in findings if x["Category"] == c)
        cats[c] = max(0, 100 - pen)
    total = sum(cats[c] * CATS[c] for c in cats) / sum(CATS[c] for c in cats)
    if any(x["Severity"] == "Critical" for x in findings):
        total = min(total, 59)                      # a critical problem means the page is not ready
    elif any(x["Severity"] == "High" for x in findings):
        total = min(total, 84)                      # "Good to go" only when no high-impact problem is left
    s = int(round(total))
    verdict = "Good to go" if s >= 85 else "Needs improvement" if s >= 65 else "Not ready"
    return s, verdict, cats


# ═══════════════════════════════════════ benchmark + AI suggestions ═══════════════════════════════════════
def benchmark(kit, kw):
    try:
        with cf.ThreadPoolExecutor(1) as ex:
            pages = ex.submit(kit.rs.competitor_pages_for, kw + " UK", 6).result(timeout=25)
    except Exception:
        return None
    pages = [x for x in pages if x.get("words", 0) > 200 and "wikipedia" not in x.get("domain", "")]
    if not pages:
        return None
    ws = sorted(x["words"] for x in pages)
    heads = Counter()
    for x in pages:
        for h in set(h.lower() for h in x.get("headings", [])):
            heads[h] += 1
    return {"median": ws[len(ws) // 2], "pages": [{"Site": x["domain"], "Title": x["title"][:80], "Words": x["words"],
                                                  "H2/H3": len(x.get("headings", []))} for x in pages],
            "headings": [h for x in pages for h in x.get("headings", [])][:120]}


def ai_suggestions(kit, p, kw, ptype, url, bench, template):
    brand = getattr(kit.cfg, "BRAND", "Sehyog Academy")
    try:
        pages = kit.rs.cached_site_pages()
        site_pages = "\n".join(f"- {x['title']}: {x['url']}" for x in pages[:60])
    except Exception:
        site_pages = ""
    outline = "\n".join(f"{'  ' * (l - 1)}H{l}: {t}" for l, t, *_ in p["headings"][:60])
    comp = ""
    if bench:
        comp = (f"Top UK results average {bench['median']} words. Their headings:\n" +
                "\n".join(f"- {h}" for h in bench["headings"][:70]))
    prompt = f"""You are a senior UK SEO strategist and education copywriter for {brand} ({getattr(kit.cfg, 'SITE_URL', '')}),
a UK tuition provider (11+, KS2/SATs, KS3, GCSE, A-Level, mock exams; online and in-person).

Page type: {ptype}. URL: {url or 'not given'}. Target keyword: {kw or 'detect it'}.
Current title: {p['title'] or '(none)'}
Current meta description: {p['desc'] or '(none)'}
Current outline:
{outline or '(no headings)'}
Page text (first 1500 words):
{' '.join(p['words'][:1500])}

{comp}

Sehyog pages available for internal links:
{site_pages or '(unknown)'}

Return JSON only:
{{"primary_keyword": "...", "secondary_keywords": ["6-10 related UK search phrases"], "search_intent": "informational|commercial|transactional|local",
 "titles": ["3 options, 50-60 characters, keyword first, end with ' | {brand}' when it fits"],
 "descriptions": ["3 options, 140-158 characters, benefit + call to action"],
 "h1": "one H1 suggestion",
 "outline": [{{"h2": "...", "h3": ["..."], "what_to_write": "1-2 sentences of exactly what this section must cover"}}],
 "content_gaps": ["specific topics/questions top results or parents expect that this page does not cover"],
 "faqs": [{{"q": "...", "a": "40-70 word answer, factual, UK context"}}],
 "internal_links": [{{"anchor": "descriptive anchor text", "url": "one of the Sehyog URLs above", "where": "which section"}}],
 "intro": "a rewritten opening paragraph (60-90 words) with the keyword in the first sentence",
 "cta": "a strong call to action line",
 "eeat": ["concrete trust improvements: tutor credentials, results, reviews, author, dates"],
 "quick_wins": ["5 highest-impact changes in order"]}}
Rules: 6-10 outline sections; 5-6 FAQs; 3-6 internal links using only the listed URLs (skip if none listed);
UK spelling; no invented statistics, prices, pass rates or names; be specific to this page, never generic."""
    data = kit.ai.ask_json(prompt, temperature=0.4)
    if not isinstance(data, dict):
        return None
    fit_t = getattr(kit.seo, "fit_title", lambda x: x)
    fit_d = getattr(kit.seo, "fit_desc", lambda x: x)
    data["titles"] = [t for t in (fit_t(t) for t in data.get("titles", []) if isinstance(t, str)) if 30 <= len(t) <= 65][:3]
    data["descriptions"] = [d for d in (fit_d(d) for d in data.get("descriptions", []) if isinstance(d, str)) if 110 <= len(d) <= 165][:3]
    return data


# ═══════════════════════════════════════ generated code ═══════════════════════════════════════
def schema_blocks(p, ai, kw, ptype, url, kit):
    brand = getattr(kit.cfg, "BRAND", "Sehyog Academy")
    site = getattr(kit.cfg, "SITE_URL", "https://www.sehyog.co.uk").rstrip("/")
    page_url = url or site + "/page-url"
    name = (ai or {}).get("h1") or (p["headings"][0][1] if p["headings"] else kw.title())
    desc = ((ai or {}).get("descriptions") or [p["desc"] or ""])[0]
    org = {"@type": "EducationalOrganization", "@id": site + "/#org", "name": brand, "url": site + "/",
           "logo": site + "/assets/logo.png", "areaServed": "GB"}
    graph = []
    if ptype in ("Homepage", "Location page"):
        graph.append({**org, "telephone": "+44 7464 772331", "address": {"@type": "PostalAddress", "addressCountry": "GB"}})
    if ptype in ("Course / service page", "Landing page"):
        graph.append({"@type": "Course", "name": name, "description": desc, "provider": {"@id": site + "/#org"},
                      "inLanguage": "en-GB", "hasCourseInstance": {"@type": "CourseInstance", "courseMode": "online"}})
        graph.append(org)
    if ptype == "Blog / guide":
        graph.append({"@type": "Article", "headline": name[:110], "description": desc, "inLanguage": "en-GB",
                      "author": {"@type": "Person", "name": "TUTOR NAME"}, "publisher": {"@id": site + "/#org"},
                      "datePublished": dt.date.today().isoformat(), "dateModified": dt.date.today().isoformat(),
                      "mainEntityOfPage": page_url})
        graph.append(org)
    faqs = [(f["q"], f["a"]) for f in (ai or {}).get("faqs", []) if isinstance(f, dict) and f.get("q")]
    if not faqs:
        heads = [h for h in p["headings"] if h[1].endswith("?")]
        for h in heads[:6]:
            nxt = h[3].find_next(["p", "li"])
            if nxt:
                faqs.append((h[1], _txt(nxt)[:400]))
    if faqs:
        graph.append({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q,
                                                          "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]})
    path = [x for x in urlparse(page_url).path.split("/") if x]
    if path:
        items = [{"@type": "ListItem", "position": 1, "name": "Home", "item": site + "/"}]
        for i, seg in enumerate(path, 2):
            items.append({"@type": "ListItem", "position": i, "name": seg.replace("-", " ").title(),
                          "item": site + "/" + "/".join(path[:i - 1])})
        graph.append({"@type": "BreadcrumbList", "itemListElement": items})
    return {"@context": "https://schema.org", "@graph": graph or [org]}


def fixed_head(p, ai, kw, url, kit):
    brand = getattr(kit.cfg, "BRAND", "Sehyog Academy")
    site = getattr(kit.cfg, "SITE_URL", "https://www.sehyog.co.uk").rstrip("/")
    t = ((ai or {}).get("titles") or [p["title"] or f"{kw.title()} | {brand}"])[0]
    d = ((ai or {}).get("descriptions") or [p["desc"] or "WRITE 140–158 CHARACTERS"])[0]
    u = url or site + "/page-url"
    e = htmllib.escape
    head = f"""<title>{e(t)}</title>
<meta name="description" content="{e(d)}">
<link rel="canonical" href="{e(u)}">
<meta name="robots" content="index, follow, max-image-preview:large">
<meta property="og:type" content="website">
<meta property="og:title" content="{e(t)}">
<meta property="og:description" content="{e(d)}">
<meta property="og:url" content="{e(u)}">
<meta property="og:image" content="{site}/assets/og-image.jpg">
<meta property="og:locale" content="en_GB">
<meta name="twitter:card" content="summary_large_image">"""
    path = urlparse(u).path or "/"
    angular = f"""// Angular route (app.routes.ts) — title + description, applied by SeoService
{{ path: '{path.strip('/')}', title: {json.dumps(t)}, data: {{ description: {json.dumps(d)} }}, loadComponent: () => import('./…').then(m => m.…) }}"""
    return head, angular


# ═══════════════════════════════════════ views ═══════════════════════════════════════
_W = {c: 10.2 for c in "abcdeghknopqsuvxyz"}
_W.update({c: 5.0 for c in "fijlrt"}); _W.update({c: 15.5 for c in "mw"}); _W.update({" ": 5.6})


def _px(s):
    return sum(_W.get(c, 13.0 if c.isupper() else 10.0) for c in s)


def _cut(s, limit):
    if _px(s) <= limit:
        return s
    out = ""
    for c in s:
        if _px(out + c + "…") > limit:
            return out.rstrip() + "…"
        out += c
    return out


def serp_html(title, desc, url):
    host = urlparse(url).netloc if url else "www.sehyog.co.uk"
    path = " › ".join(x for x in urlparse(url).path.split("/") if x) if url else "page"
    e = htmllib.escape
    return f"""<div style="background:#fff;border-radius:12px;padding:18px 20px;font-family:Arial,sans-serif;max-width:640px">
<div style="display:flex;align-items:center;gap:10px"><div style="width:28px;height:28px;border-radius:50%;background:#EEF1F7;
display:flex;align-items:center;justify-content:center;font-size:12px;color:#334">S</div><div><div style="font-size:14px;color:#202124">Sehyog Academy</div>
<div style="font-size:12px;color:#4d5156">{e(host)} › {e(path)}</div></div></div>
<div style="font-size:20px;color:#1a0dab;margin-top:6px;line-height:1.3">{e(_cut(title or '(no title: Google will invent one)', 580))}</div>
<div style="font-size:14px;color:#4d5156;line-height:1.58;margin-top:3px">{e(_cut(desc or '(no meta description: Google will pick text from the page)', 1240))}</div></div>"""


def code_view(src, findings, only_issues):
    lines = src.split("\n")
    by_line = {}
    for x in findings:
        if isinstance(x["Line"], int) and x["Severity"] != "Pass":
            by_line.setdefault(x["Line"], []).append(x)
    show = set()
    if only_issues:
        for ln in by_line:
            show.update(range(max(1, ln - 2), min(len(lines), ln + 2) + 1))
    else:
        show = set(range(1, len(lines) + 1))
    rows, prev = [], 0
    for i in sorted(show):
        if prev and i != prev + 1:
            rows.append('<div style="color:#56627d;padding:2px 10px">⋯</div>')
        iss = by_line.get(i)
        col = SEV_COLOR[min((x["Severity"] for x in iss), key=lambda s: SEV[s])] if iss else None
        bg = f"background:{col}22;border-left:3px solid {col};" if col else "border-left:3px solid transparent;"
        note = ""
        if iss:
            note = "".join(f'<div style="color:{SEV_COLOR[x["Severity"]]};font:600 12px/1.5 Inter,sans-serif;padding:2px 0 4px 54px">'
                           f'▲ {htmllib.escape(x["Severity"])} · {htmllib.escape(x["Issue"])} → {htmllib.escape(x["Fix"][:160])}</div>' for x in iss)
        rows.append(f'<div style="{bg}white-space:pre-wrap;word-break:break-all;padding:1px 10px">'
                    f'<span style="color:#56627d;display:inline-block;width:44px;user-select:none">{i}</span>'
                    f'{htmllib.escape(lines[i - 1][:400]) or " "}</div>{note}')
        prev = i
    return (f'<div style="background:#0B1222;border:1px solid #1E2A44;border-radius:12px;max-height:620px;overflow:auto;'
            f'font:12.5px/1.6 ui-monospace,Menlo,Consolas,monospace;color:#D6DEEE;padding:8px 0">{"".join(rows) or "<div style=padding:10px>No issues tied to specific lines.</div>"}</div>')


def score_card(s, verdict, cats):
    col = "#2ED3A0" if s >= 85 else "#FFB020" if s >= 65 else "#FF5C7A"
    bars = "".join(f'<div style="display:flex;align-items:center;gap:10px;margin:7px 0"><span style="width:120px;color:#AFC0E0;font-size:13px">{c}</span>'
                   f'<div style="flex:1;height:8px;background:#1A2440;border-radius:6px;overflow:hidden"><div style="width:{v}%;height:100%;'
                   f'background:{"#2ED3A0" if v >= 85 else "#FFB020" if v >= 60 else "#FF5C7A"};border-radius:6px;transition:width 1s"></div></div>'
                   f'<span style="width:34px;text-align:right;color:#E7ECF6;font-size:13px">{v}</span></div>' for c, v in cats.items())
    return f"""<div style="display:flex;gap:28px;align-items:center;flex-wrap:wrap;background:#0F1730;border:1px solid #1E2A44;border-radius:16px;padding:22px">
<div style="position:relative;width:140px;height:140px;flex:none">
<svg viewBox="0 0 36 36" style="width:140px;height:140px;transform:rotate(-90deg)"><circle cx="18" cy="18" r="15.9" fill="none" stroke="#1A2440" stroke-width="3"/>
<circle cx="18" cy="18" r="15.9" fill="none" stroke="{col}" stroke-width="3" stroke-linecap="round" stroke-dasharray="{s} 100"/></svg>
<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center">
<div style="font:700 36px Inter,sans-serif;color:#E7ECF6">{s}</div><div style="font-size:12px;color:#8C98B3">/ 100</div></div></div>
<div style="flex:1;min-width:260px"><div style="display:inline-block;padding:6px 14px;border-radius:999px;background:{col}22;color:{col};
font:700 14px Inter,sans-serif;letter-spacing:.3px;margin-bottom:10px">{verdict.upper()}</div>{bars}</div></div>"""


def report_md(r):
    p, ai = r["p"], r.get("ai") or {}
    md = [f"# On-page SEO report: {r['url'] or 'pasted page'}", f"Checked {dt.datetime.now():%d %b %Y, %H:%M} · keyword: **{r['kw']}** · page type: {r['ptype']}",
          f"## Score: {r['score']}/100 · {r['verdict']}", "\n".join(f"- {c}: {v}/100" for c, v in r["cats"].items())]
    issues = [x for x in r["findings"] if x["Severity"] != "Pass"]
    md.append(f"## Fix list ({len(issues)})")
    for k, x in enumerate(issues, 1):
        md.append(f"{k}. **[{x['Severity']}] {x['Issue']}**{' (line ' + str(x['Line']) + ')' if x['Line'] else ''}. {x['Fix']} {x['Why it matters']}")
    if ai:
        md += ["## Recommended title options", "\n".join(f"- {t} ({len(t)} chars)" for t in ai.get("titles", [])),
               "## Recommended meta descriptions", "\n".join(f"- {d} ({len(d)} chars)" for d in ai.get("descriptions", [])),
               f"## Recommended H1\n{ai.get('h1', '')}", "## Recommended outline"]
        for s in ai.get("outline", []):
            if isinstance(s, dict):
                md.append(f"- **H2: {s.get('h2', '')}**: {s.get('what_to_write', '')}" +
                          "".join(f"\n  - H3: {h}" for h in s.get("h3", []) or []))
        md += ["## Content gaps", "\n".join(f"- {g}" for g in ai.get("content_gaps", [])),
               "## FAQs to add", "\n\n".join(f"**{f.get('q')}**\n{f.get('a')}" for f in ai.get("faqs", []) if isinstance(f, dict)),
               "## Internal links to add", "\n".join(f"- '{l.get('anchor')}' → {l.get('url')} ({l.get('where')})" for l in ai.get("internal_links", []) if isinstance(l, dict)),
               f"## Rewritten intro\n{ai.get('intro', '')}", f"## Call to action\n{ai.get('cta', '')}",
               "## Trust (E-E-A-T)", "\n".join(f"- {x}" for x in ai.get("eeat", [])),
               "## Quick wins", "\n".join(f"{i}. {x}" for i, x in enumerate(ai.get("quick_wins", []), 1))]
    passed = [x["Issue"] for x in r["findings"] if x["Severity"] == "Pass"]
    if passed:
        md += ["## Already good", "\n".join(f"- {x}" for x in passed)]
    return "\n\n".join(md)


# ═══════════════════════════════════════ UI ═══════════════════════════════════════
def render(engine_ready, kit):
    th = kit.th
    S = st.session_state
    left, right = st.columns([4, 7], gap="large")
    with left:
        st.markdown('<div class="sx-label" style="margin:2px 0 8px">Page to check</div>', unsafe_allow_html=True)
        how = st.radio("Source", ["Paste HTML", "Page URL", "Upload .html"], horizontal=True, key="p5_how", label_visibility="collapsed")
        src, url = "", ""
        if how == "Paste HTML":
            src = st.text_area("HTML code", key="p5_html", height=260,
                               placeholder="Paste the full page HTML, the rendered HTML (DevTools → Elements → Copy outerHTML) or an Angular component template")
            url = st.text_input("Page URL (optional, for canonical and link checks)", key="p5_url_opt", placeholder="https://www.sehyog.co.uk/11plus-mock-test")
        elif how == "Page URL":
            url = st.text_input("Page URL", key="p5_url", placeholder="https://www.sehyog.co.uk/11plus-mock-test")
        else:
            up = st.file_uploader("HTML file", type=["html", "htm"], key="p5_up")
            if up:
                src = up.getvalue().decode("utf-8", "replace")
            url = st.text_input("Page URL (optional)", key="p5_url_up")
        kw = st.text_input("Target keyword (optional, detected if empty)", key="p5_kw", placeholder="e.g. 11 plus mock test Kent")
        ptype = st.selectbox("Page type", ["Course / service page", "Blog / guide", "Location page", "Homepage", "Landing page", "Other"], key="p5_type")
        c1, c2 = st.columns(2)
        use_ai = c1.checkbox("AI content suggestions", value=engine_ready, disabled=not engine_ready, key="p5_ai")
        use_bench = c2.checkbox("Compare with top UK results", value=True, key="p5_bench")
        go = st.button("Check page", type="primary", width="stretch", key="p5_go")
    with right:
        if go:
            note = ""
            with st.status("Checking the page…", expanded=True) as stat:
                try:
                    if how == "Page URL":
                        if not url.startswith("http"):
                            st.error("Enter a full URL starting with https://")
                            return
                        st.write("Fetching the page…")
                        src, note = fetch_url(url)
                    if not src.strip():
                        st.error("Paste some HTML first.")
                        return
                    src, formatted = prepare(src)
                    template = is_template(src)
                    p = parse(src)
                    kw_used = kw.strip() or detect_keyword(p)
                    st.write(f"Parsed {len(p['words'])} words, {len(p['headings'])} headings, {len(p['links'])} links, {len(p['imgs'])} images · keyword: {kw_used or 'none'}")
                    pool = cf.ThreadPoolExecutor(2)
                    bench_f = pool.submit(benchmark, kit, kw_used) if (use_bench and kw_used) else None
                    bench = None
                    if bench_f:
                        st.write("Reading the top UK results for this keyword…")
                        try:
                            bench = bench_f.result(timeout=30)
                        except Exception:
                            bench = None
                        st.write(f"Benchmark: {len(bench['pages'])} pages, median {bench['median']} words" if bench else "Benchmark: top results not reachable from this server")
                    findings = run_checks(p, src, kw_used, ptype, template, url.strip(), bench)
                    s, verdict, cats = score(findings, template)
                    ai = None
                    if use_ai and engine_ready:
                        st.write("Writing content suggestions…")
                        try:
                            ai = ai_suggestions(kit, p, kw_used, ptype, url.strip(), bench, template)
                        except Exception as e:
                            st.write(f"AI suggestions unavailable: {str(e)[:120]}")
                    pool.shutdown(wait=False)
                    S.p5 = {"src": src, "p": p, "kw": kw_used, "ptype": ptype, "url": url.strip(), "template": template,
                            "formatted": formatted, "note": note, "bench": bench, "findings": findings, "score": s,
                            "verdict": verdict, "cats": cats, "ai": ai}
                    stat.update(label=f"Done · {s}/100 · {verdict}", state="complete", expanded=False)
                except Exception as e:
                    stat.update(label="Check failed", state="error")
                    st.error(f"Could not check this page: {type(e).__name__}: {str(e)[:200]}")
                    return
        r = S.get("p5")
        if not r:
            st.markdown(th.card('<div style="color:#AFC0E0;line-height:1.7">Paste a page\'s HTML (or give its URL) to get a score, '
                                "every problem highlighted on its line, the exact fix, and full content suggestions: titles, meta "
                                "descriptions, H1, outline, content gaps against top UK results, FAQs, internal links and ready "
                                "schema.</div>", "On-page SEO checker"), unsafe_allow_html=True)
            return
        _results(kit, r)


def _results(kit, r):
    th = kit.th
    if r["note"]:
        st.info(r["note"])
    if r["template"]:
        st.caption("Angular template detected: head tags (title, meta, canonical) live in the route/SeoService, so they're not scored here.")
    if r["formatted"]:
        st.caption("The HTML was minified, so it was formatted first; line numbers refer to the formatted code below.")
    st.markdown(score_card(r["score"], r["verdict"], r["cats"]), unsafe_allow_html=True)
    issues = [x for x in r["findings"] if x["Severity"] != "Pass"]
    counts = Counter(x["Severity"] for x in issues)
    st.markdown(th.kpis([(counts.get("Critical", 0), "Critical", "warn" if counts.get("Critical") else "ok"),
                         (counts.get("High", 0), "High", "warn" if counts.get("High") else "ok"),
                         (counts.get("Medium", 0) + counts.get("Low", 0), "Medium / low", ""),
                         (sum(1 for x in r["findings"] if x["Severity"] == "Pass"), "Passed", "ok")]), unsafe_allow_html=True)
    ai = r.get("ai") or {}
    tabs = st.tabs(["Fix list", "Highlighted code", "Content suggestions", "Google preview", "Schema", "Fixed head", "Benchmark", "Report"])
    with tabs[0]:
        for x in issues:
            col = SEV_COLOR[x["Severity"]]
            with st.expander(f"{x['Severity'].upper()} · {x['Issue']}" + (f"  (line {x['Line']})" if x["Line"] else "")):
                if x["Why it matters"]:
                    st.markdown(f"**Why it matters:** {x['Why it matters']}")
                st.markdown(f"**Fix:** {x['Fix']}")
                if x["Snippet"]:
                    st.code(x["Snippet"], language="html")
                if x["Code"]:
                    st.markdown("**Corrected code**")
                    st.code(x["Code"], language="html")
        passed = [x["Issue"] for x in r["findings"] if x["Severity"] == "Pass"]
        if passed:
            st.markdown(th.card("".join(f'<div class="sx-check"><span>{th.esc(t)}</span><span class="d" style="color:#2ED3A0">pass</span></div>'
                                        for t in passed), "Already good"), unsafe_allow_html=True)
    with tabs[1]:
        only = st.toggle("Show only lines with issues", value=True, key="p5_only")
        st.markdown(code_view(r["src"], r["findings"], only), unsafe_allow_html=True)
        st.caption("Coloured lines: red critical, amber high, blue medium, grey low. Issues without a line (e.g. word count) are in the Fix list.")
    with tabs[2]:
        if not ai:
            st.info("Turn on 'AI content suggestions' and check again to get titles, outline, FAQs and more.")
        else:
            c1, c2 = st.columns(2)
            with c1:
                st.markdown(f"**Primary keyword:** {ai.get('primary_keyword', r['kw'])}  \n**Search intent:** {ai.get('search_intent', '–')}")
                st.markdown("**Related keywords to use:** " + ", ".join(ai.get("secondary_keywords", [])[:10]))
            with c2:
                st.markdown(f"**Suggested H1:** {ai.get('h1', '')}")
                st.markdown(f"**Call to action:** {ai.get('cta', '')}")
            st.markdown("**Title options**")
            st.dataframe(pd.DataFrame([{"Title": t, "Chars": len(t)} for t in ai.get("titles", [])]), hide_index=True, width="stretch")
            st.markdown("**Meta description options**")
            st.dataframe(pd.DataFrame([{"Description": d, "Chars": len(d)} for d in ai.get("descriptions", [])]), hide_index=True, width="stretch")
            st.markdown("**Recommended outline**")
            for s_ in ai.get("outline", []):
                if isinstance(s_, dict):
                    st.markdown(f"- **H2 · {s_.get('h2', '')}**: {s_.get('what_to_write', '')}" +
                                "".join(f"\n    - H3 · {h}" for h in (s_.get("h3") or [])))
            if ai.get("content_gaps"):
                st.markdown("**Content gaps (missing vs what searchers and top pages cover)**")
                st.markdown("\n".join(f"- {g}" for g in ai["content_gaps"]))
            if ai.get("intro"):
                st.markdown("**Rewritten intro**")
                st.code(ai["intro"], language=None, wrap_lines=True)
            if ai.get("faqs"):
                st.markdown("**FAQs to add** (also in the Schema tab as FAQPage)")
                for f_ in ai["faqs"]:
                    if isinstance(f_, dict):
                        st.markdown(f"**{f_.get('q')}**  \n{f_.get('a')}")
            if ai.get("internal_links"):
                st.markdown("**Internal links to add**")
                st.dataframe(pd.DataFrame([l for l in ai["internal_links"] if isinstance(l, dict)]), hide_index=True, width="stretch")
            if ai.get("eeat"):
                st.markdown("**Trust (E-E-A-T)**\n" + "\n".join(f"- {x}" for x in ai["eeat"]))
            if ai.get("quick_wins"):
                st.markdown("**Quick wins, in order**\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(ai["quick_wins"], 1)))
    with tabs[3]:
        p = r["p"]
        st.markdown("**Now**")
        st.markdown(serp_html(p["title"], p["desc"], r["url"]), unsafe_allow_html=True)
        if ai.get("titles"):
            st.markdown("**With the recommended title and description**")
            st.markdown(serp_html(ai["titles"][0], (ai.get("descriptions") or [p["desc"]])[0], r["url"]), unsafe_allow_html=True)
        st.caption("Approximate desktop truncation (about 580 px title, about 920 px per description line).")
    with tabs[4]:
        js = json.dumps(schema_blocks(r["p"], ai, r["kw"], r["ptype"], r["url"], kit), indent=2, ensure_ascii=False)
        st.code(f'<script type="application/ld+json">\n{js}\n</script>', language="html")
        st.caption("Replace placeholders (logo path, TUTOR NAME) and test at search.google.com/test/rich-results before publishing.")
    with tabs[5]:
        head, angular = fixed_head(r["p"], ai, r["kw"], r["url"], kit)
        st.markdown("**Complete <head> SEO block**")
        st.code(head, language="html")
        st.markdown("**Angular version** (with the SeoService from Site Audit → Source code → Fix pack)")
        st.code(angular, language="typescript")
    with tabs[6]:
        b = r.get("bench")
        if not b:
            st.info("No benchmark: turn on 'Compare with top UK results' (needs a keyword), or the results weren't reachable from this server.")
        else:
            st.markdown(f"Top UK results for **{r['kw']}**: median **{b['median']} words** · this page: **{len(r['p']['words'])} words**")
            st.dataframe(pd.DataFrame(b["pages"]), hide_index=True, width="stretch")
    with tabs[7]:
        md = report_md(r)
        c1, c2 = st.columns(2)
        try:
            pdf_bytes = kit.pdf.build_pdf(md, {"meta_title": "On-page SEO report", "slug": "on-page-seo-report"})
            c1.download_button("Download PDF report", pdf_bytes, "sehyog-page-seo-report.pdf", "application/pdf", type="primary", width="stretch")
        except Exception:
            pass
        c2.download_button("Download Markdown", md, "sehyog-page-seo-report.md", "text/markdown", width="stretch")
        st.markdown(md)

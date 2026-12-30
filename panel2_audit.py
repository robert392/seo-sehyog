"""
PANEL 2 — Site Audit for www.sehyog.co.uk
Full technical and on-page audit of the LIVE website, rendered in a real Chrome browser
(needed for Angular: the raw HTML has no content until JavaScript runs).

Every finding is rule-based and comes with evidence (page, element, value) so it can be verified.
AI is only used, on request, to turn the findings into a prioritised fix plan.

Plugs into streamlit_app.py:  render(engine_ready, kit)  where kit gives cfg, ai, th, pdf, rs.
"""
import os
import re
import io
import json
import time
import math
import shutil
import random
import string
import hashlib
import threading
import datetime as dt
import concurrent.futures as cf
from urllib.parse import urlparse, urljoin, urldefrag

import requests
import pandas as pd
import streamlit as st
from bs4 import BeautifulSoup

PANEL = {"id": "audit", "phase": 2, "title": "Site Audit",
         "subtitle": "Full technical and on-page audit of the live website"}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36 SehyogAudit/1.0")
SEV_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
SEV_WEIGHT = {"Critical": 10, "High": 5, "Medium": 2, "Low": 0.5}
NOT_FOUND_TEXT = re.compile(r"(page not found|404|doesn.t exist|does not exist|no longer available|cannot be found)", re.I)
GENERIC_ANCHOR = re.compile(r"^(click here|here|read more|more|learn more|this|link|go|details)$", re.I)
COURSE_URL = re.compile(r"(tuition|mock|course|11-?plus|eleven|gcse|a-?level|ks2|ks3|sats|bootcamp|class|program)", re.I)


# ═══════════════════════════════════════ browser ═══════════════════════════════════════
def _find_browser():
    """Chromium + chromedriver: Streamlit Cloud (packages.txt), env overrides, or local installs."""
    chrome = os.environ.get("CHROME_BIN")
    if not chrome:
        for p in ("/usr/bin/chromium", shutil.which("chromium") or "", "/usr/bin/chromium-browser", "/usr/lib/chromium/chromium",
                  shutil.which("chromium-browser") or "", shutil.which("google-chrome") or "", "/usr/bin/google-chrome"):
            if p and os.path.exists(p):
                chrome = p
                break
    driver = os.environ.get("CHROMEDRIVER")
    if not driver:
        for p in ("/usr/bin/chromedriver", "/usr/lib/chromium/chromedriver", shutil.which("chromedriver") or ""):
            if p and os.path.exists(p):
                driver = p
                break
    return chrome, driver


LINK_SCRIPT_OPEN = r"""
document.querySelectorAll('[aria-expanded="false"], .navbar-toggler, .menu-toggle, .hamburger, [class*="dropdown-toggle"]')
  .forEach(function (el) { try { el.dispatchEvent(new MouseEvent('mouseover', {bubbles: true})); el.click(); } catch (e) {} });
"""
LINK_SCRIPT = r"""
var out = [];
document.querySelectorAll('a[href], [routerlink], [ng-reflect-router-link], [data-href]').forEach(function (el) {
  var h = el.getAttribute('href') || el.getAttribute('routerlink') || el.getAttribute('ng-reflect-router-link') || el.getAttribute('data-href');
  if (h) out.push([h, (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 80)]);
});
return out;
"""


# Google indexes the mobile version of every page (mobile-first indexing), so the audit renders as a phone
MOBILE_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36 "
             "(compatible; SehyogAudit/1.0)")


SPA_NAV_JS = r"""
var d = arguments[0], path = arguments[1];
document.title = d.title || '';
function setOrRemove(sel, make, attr, val) {
  var el = document.querySelector(sel);
  if (val) { if (!el) { el = make(); document.head.appendChild(el); } el.setAttribute(attr, val); }
  else if (el) { el.remove(); }
}
setOrRemove('meta[name="description"]', function(){var m=document.createElement('meta');m.name='description';return m;}, 'content', d.desc);
setOrRemove('link[rel="canonical"]', function(){var l=document.createElement('link');l.rel='canonical';return l;}, 'href', d.canonical);
document.querySelectorAll('meta[name="robots"],meta[property^="og:"],meta[name^="twitter:"],script[type="application/ld+json"]')
  .forEach(function(e){ e.remove(); });
history.pushState({}, '', path);
window.dispatchEvent(new PopStateEvent('popstate', {state: {}}));
"""


class Renderer:
    """One headless Chrome per worker thread."""
    def __init__(self):
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        chrome, driver = _find_browser()
        opts = Options()
        for a in ("--headless=new", "--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--disable-extensions",
                  "--window-size=412,915", "--blink-settings=imagesEnabled=false", f"--user-agent={MOBILE_UA}"):
            opts.add_argument(a)
        if chrome:
            opts.binary_location = chrome
        opts.page_load_strategy = "eager"          # don't wait for every sub-resource; we wait for the content ourselves
        self.d = webdriver.Chrome(service=Service(driver) if driver else Service(), options=opts)
        self.d.set_page_load_timeout(30)
        try:                                        # skip trackers, chat widgets, fonts and video: not needed for SEO checks
            self.d.execute_cdp_cmd("Network.enable", {})
            self.d.execute_cdp_cmd("Network.setBlockedURLs", {"urls": [
                "*google-analytics.com*", "*googletagmanager.com*", "*clarity.ms*", "*facebook.net*", "*facebook.com/tr*",
                "*hotjar.com*", "*doubleclick.net*", "*tawk.to*", "*youtube.com/embed*", "*.woff*", "*.ttf*", "*.mp4*",
                "*.css", "*.css?*", "*.png", "*.jpg", "*.jpeg", "*.webp", "*.gif", "*.svg", "*fonts.googleapis.com*"]})
        except Exception:
            pass

    spa = False                 # set after the first full load if the site is an Angular app
    head_defaults = None        # <head> values from index.html, restored before each in-app navigation

    def _defaults(self, url):
        """Title / description / canonical exactly as the server sends them (index.html)."""
        if self.head_defaults is None:
            try:
                origin = "{0.scheme}://{0.netloc}/".format(urlparse(url))
                soup = BeautifulSoup(requests.get(origin, headers={"User-Agent": UA}, timeout=10).text, "html.parser")
                md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
                can = soup.find("link", rel=lambda v: v and "canonical" in v)
                Renderer.head_defaults = {"title": soup.title.get_text() if soup.title else "",
                                          "desc": (md.get("content") or "") if md else "",
                                          "canonical": can.get("href", "") if can else ""}
            except Exception:
                Renderer.head_defaults = {"title": "", "desc": "", "canonical": ""}
        return self.head_defaults

    def _spa_nav(self, url):
        """Open the next page inside the already-running Angular app (like a visitor clicking a link): no reload,
        no re-bootstrap, several times faster. <head> is reset to the index.html values first, so a page that sets
        no title/description shows exactly what a fresh load would. Returns False to fall back to a full load."""
        u, cur = urlparse(url), urlparse(self.d.current_url)
        if not self.spa or u.netloc != cur.netloc:
            return False
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        sig_js = ("var t=(document.body&&document.body.innerText)||'';var h=0;for(var i=0;i<t.length;i+=7){h=(h*31+t.charCodeAt(i))|0;}"
                  "return [location.pathname, t.length, h, document.querySelectorAll('a[href],[routerlink]').length]")
        before = self.d.execute_script(sig_js)
        self.d.execute_script(SPA_NAV_JS, self._defaults(url), path)
        t_end, changed_by = time.time() + 6, time.time() + 3
        last, stable, changed = None, 0, False
        while time.time() < t_end:
            time.sleep(0.25)
            sig = self.d.execute_script(sig_js)
            if sig[0].rstrip("/") != (u.path or "/").rstrip("/"):
                return False                                    # router redirected or ignored the navigation
            changed = changed or sig[1:3] != before[1:3]
            if not changed and time.time() > changed_by:
                return False                                    # nothing re-rendered: use a full load to be sure
            if changed and sig == last:
                stable += 1
                if stable >= 2:
                    return True
            else:
                stable = 0
            last = sig
        return changed

    def render(self, url):
        t0 = time.time()
        try:
            if self._spa_nav(url):
                links = self.d.execute_script(LINK_SCRIPT) or []
                return {"ok": True, "html": self.d.page_source, "final_url": self.d.current_url, "links": links,
                        "ms": int((time.time() - t0) * 1000), "fast": True}
        except Exception:
            pass
        try:
            self.d.get(url)
        except Exception as e:
            return {"ok": False, "error": f"render failed: {str(e)[:120]}", "ms": int((time.time() - t0) * 1000)}
        try:
            start = time.time()
            end = start + 15
            last, stable, first_text = None, 0, None
            time.sleep(0.3)
            while time.time() < end:
                sig = self.d.execute_script(
                    "return [document.readyState, (document.body && document.body.innerText || '').length,"
                    " document.querySelectorAll('a[href],[routerlink],[ng-reflect-router-link]').length,"
                    " (document.body && document.body.innerText || '').slice(0, 200)]")
                if first_text is None:
                    first_text = sig[3]
                # a splash/loader screen is stable too: wait until the app has replaced it (or 6 s have passed)
                moved_on = sig[3] != first_text or sig[1] > 150 or sig[2] > 0 or time.time() - start > 5
                if sig[0] == "complete" and sig == last and sig[1] > 0 and moved_on:
                    stable += 1
                    if stable >= 2:
                        break
                else:
                    stable = 0
                last = sig
                time.sleep(0.35)
            # open collapsed menus / dropdowns so their links exist in the DOM
            try:
                self.d.execute_script(LINK_SCRIPT_OPEN)
                time.sleep(0.5)
            except Exception:
                pass
            links = []
            try:
                links = self.d.execute_script(LINK_SCRIPT) or []
            except Exception:
                pass
            try:
                if not self.spa and self.d.execute_script("return !!document.querySelector('[ng-version]')"):
                    self.spa = True
            except Exception:
                pass
            return {"ok": True, "html": self.d.page_source, "final_url": self.d.current_url, "links": links,
                    "ms": int((time.time() - t0) * 1000)}
        except Exception as e:
            return {"ok": False, "error": f"render failed: {str(e)[:120]}", "ms": int((time.time() - t0) * 1000)}

    def close(self):
        try:
            self.d.quit()
        except Exception:
            pass


def browser_diagnostics():
    chrome, driver = _find_browser()
    try:
        import selenium
        sel = selenium.__version__
    except Exception:
        sel = None
    return {"selenium": sel, "chrome": chrome, "driver": driver}


@st.cache_resource(show_spinner=False)
def _launch_test(chrome, driver):
    """Start Chrome once per server to prove it works; returns (ok, message)."""
    try:
        r = Renderer()
        r.d.get("data:text/html,<p>ok</p>")
        r.close()
        return True, chrome
    except Exception as e:
        return False, f"Chrome is installed but could not start: {type(e).__name__}: {str(e).splitlines()[0][:180]}"


def browser_available():
    diag = browser_diagnostics()
    if not diag["selenium"]:
        return False, "Selenium is missing. requirements.txt on GitHub must contain the line: selenium>=4.20"
    if not diag["chrome"]:
        return False, "Chromium is missing. packages.txt on GitHub must contain the lines: chromium and chromium-driver"
    return _launch_test(diag["chrome"], diag["driver"])


# ═══════════════════════════════════════ fetch + parse ═══════════════════════════════════════
def host_of(u):
    return urlparse(u).netloc.lower().replace("www.", "")


def norm(u):
    u = urldefrag(u)[0]
    p = urlparse(u)
    path = p.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return f"{p.scheme}://{p.netloc.lower()}{path}" + (f"?{p.query}" if p.query else "")


def raw_fetch(url):
    """What a crawler sees before JavaScript: status, redirects, headers, raw HTML signals."""
    t0 = time.time()
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en-GB"}, timeout=12, allow_redirects=True)
    except Exception as e:
        return {"status": None, "error": f"{type(e).__name__}", "chain": [], "final": url, "ms": None}
    soup = BeautifulSoup(r.text, "html.parser") if "html" in r.headers.get("Content-Type", "") else None
    body_text = soup.get_text(" ", strip=True) if soup else ""
    return {"status": r.status_code, "final": r.url, "chain": [h.url for h in r.history] + ([r.url] if r.history else []),
            "codes": [h.status_code for h in r.history], "ms": int((time.time() - t0) * 1000),
            "ctype": r.headers.get("Content-Type", ""), "x_robots": r.headers.get("X-Robots-Tag", ""),
            "raw_title": soup.title.get_text(strip=True) if soup and soup.title else "",
            "raw_h1": len(soup.find_all("h1")) if soup else 0, "raw_words": len(body_text.split()),
            "raw_desc": bool(soup and soup.find("meta", attrs={"name": re.compile("^description$", re.I)}))}


def parse_page(html, url, site_host):
    soup = BeautifulSoup(html, "html.parser")
    ld_blocks = [s.string or s.get_text() or "" for s in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.I)})]
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    robots = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
    can = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
    html_tag = soup.find("html")
    headings = [(int(h.name[1]), h.get_text(" ", strip=True)) for h in soup.find_all(re.compile("^h[1-6]$"))]
    text = (soup.body or soup).get_text(" ", strip=True)
    # JSON-LD
    schema_types, schema_errors, schema_nodes = [], [], []
    for block in ld_blocks:
        try:
            data = json.loads(block)
            stack = [data]
            while stack:
                n = stack.pop()
                if isinstance(n, list):
                    stack.extend(n)
                elif isinstance(n, dict):
                    if "@graph" in n:
                        stack.extend(n["@graph"] if isinstance(n["@graph"], list) else [n["@graph"]])
                    t = n.get("@type")
                    if t:
                        schema_types += t if isinstance(t, list) else [t]
                        schema_nodes.append(n)
        except Exception as e:
            schema_errors.append(str(e)[:80])
    # visible text (body without nav/footer for word count)
    body = soup.body or soup
    text = body.get_text(" ", strip=True)
    main = soup.find("main")
    main_words = len((main or body).get_text(" ", strip=True).split())
    # links
    internal, external = [], []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")) or not href:
            continue
        absu = norm(urljoin(url, href))
        item = {"url": absu, "anchor": a.get_text(" ", strip=True)[:80], "nofollow": "nofollow" in (a.get("rel") or [])}
        (internal if host_of(absu) == site_host else external).append(item)
    imgs = []
    for im in soup.find_all("img"):
        src = im.get("src") or im.get("data-src") or ""
        if src.startswith("data:") or not src:
            continue
        imgs.append({"src": urljoin(url, src), "alt": im.get("alt"), "role": im.get("role") or "",
                     "aria_hidden": im.get("aria-hidden") == "true",
                     "sized": bool(im.get("width") and im.get("height")) or "aspect-ratio" in (im.get("style") or "")})
    faqs = []
    for h in soup.find_all(re.compile("^h[2-4]$")):
        q = h.get_text(" ", strip=True)
        if q.endswith("?"):
            nxt = h.find_next(["p", "div", "li"])
            a = nxt.get_text(" ", strip=True) if nxt else ""
            if a and not a.endswith("?"):
                faqs.append((q, a[:600]))
    phones = sorted({re.sub(r"\D", "", m)[-10:] for m in re.findall(r"(?:\+44\s?7\d{3}|\(?07\d{3}\)?|\+44\s?\(?0?\d{2,4}\)?|\(?0\d{2,4}\)?)[\s\d]{6,10}\d", text)})
    emails = sorted({e.lower() for e in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text)})
    og = {p: (soup.find("meta", attrs={"property": f"og:{p}"}) or {}).get("content", "") for p in ("title", "description", "image")}
    insecure = [x.get("src") or x.get("href") for x in soup.find_all(["img", "script", "link", "iframe"])
                if (x.get("src") or x.get("href") or "").startswith("http://")]
    return {"title": soup.title.get_text(" ", strip=True) if soup.title else "",
            "desc": (md.get("content") or "").strip() if md else None,
            "robots": (robots.get("content") or "").lower() if robots else "",
            "canonical": can.get("href", "").strip() if can else "",
            "lang": html_tag.get("lang", "") if html_tag else "",
            "viewport": bool(soup.find("meta", attrs={"name": "viewport"})),
            "headings": headings, "words": len(text.split()), "main_words": main_words,
            "text_sig": hashlib.md5(re.sub(r"\s+", " ", text[:600]).encode()).hexdigest(),
            "text_head": text[:300], "schema": sorted(set(schema_types)), "schema_errors": schema_errors,
            "schema_nodes": schema_nodes[:12], "faqs": faqs[:12], "phones": phones, "emails": emails,
            "main_text": (main or body).get_text(" ", strip=True)[:6000],
            "empty_headings": sum(1 for lvl, h in headings if not h.strip()),
            "internal": internal, "external": external, "images": imgs, "og": og, "insecure": insecure[:10]}


# ═══════════════════════════════════════ site-level checks ═══════════════════════════════════════
SKIP_PATH = re.compile(r"(^\*\*|:|\*|login|signin|sign-in|signup|sign-up|register|admin|dashboard|account|profile|logout|"
                       r"(?:^|/)(?:forgot[\w-]*|basket|my-[\w-]+|wishlist|orders?)(?:/|$)|"
                       r"(?:^|/)(?:add|edit|update|delete|archive|archived|manage|create|change|upload|import|export)-[\w-]*|"
                       r"(?:^|/)(?:students?|users?|staff|teachers?-panel|panel|reports?|settings|inbox|attendance|invoices?)(?:/|$)|"
                       r"checkout|cart|payment|reset|verify|otp|auth|callback|^404|not-found|thank|assets/|\.(js|css|png|jpe?g|svg|webp|json|ico)$)", re.I)


def bundle_paths(site, log=lambda *_: None):
    """Read the compiled Angular app (main bundle + every lazy chunk) and collect page paths:
    route definitions, routerLink targets and router.navigate() calls."""
    try:
        home = requests.get(site + "/", headers={"User-Agent": UA}, timeout=12).text
    except Exception:
        return [], 0
    queue = re.findall(r'<script[^>]+src=["\']([^"\']+\.js)', home) + re.findall(r'<link[^>]+href=["\']([^"\']+\.js)', home)
    seen, files, routes, links = set(), 0, [], []
    while queue and files < 80:
        src = queue.pop(0)
        url = src if src.startswith("http") else urljoin(site + "/", src)
        if url in seen or host_of(url) != host_of(site):
            continue
        seen.add(url)
        try:
            js = requests.get(url, headers={"User-Agent": UA}, timeout=12).text
        except Exception:
            continue
        files += 1
        for c in re.findall(r'["\'(]\.{0,2}/?((?:[\w\-]+/)*(?:chunk|main|polyfills|\d+|[\w\-]+-[A-Z0-9]{6,})[\w\-.]*\.js)["\')]', js):
            queue.append(urljoin(url, c))
        routes += re.findall(r'path\s*:\s*["\']([^"\']{1,80})["\']', js)
        links += re.findall(r'routerLink["\']?\s*[,:]\s*["\'](/[^"\']{1,80})["\']', js)
        links += re.findall(r'navigate(?:ByUrl)?\(\s*\[?\s*["\'](/[^"\']{1,80})["\']', js)
        links += re.findall(r'["\']href["\']\s*,\s*["\'](/[a-z0-9][^"\']{1,80})["\']', js)
    out = []
    for r in routes + links:
        r = r.strip().lstrip("/")
        if r and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_\-./]*", r) and not SKIP_PATH.search(r):
            out.append(norm(f"{site}/{r}"))
    out = list(dict.fromkeys(out))
    log(f"Angular build: {files} JS files read · {len(out)} page paths found")
    return out, files


def check_robots(site):
    try:
        r = requests.get(site + "/robots.txt", headers={"User-Agent": UA}, timeout=8)
        txt = r.text if r.status_code == 200 else ""
        real = "text/plain" in r.headers.get("Content-Type", "") or re.search(r"(?im)^\s*user-agent\s*:", txt)
        if not real or "<html" in txt[:500].lower():
            return {"ok": False, "sitemaps": [], "blocks_all": False, "note": "returns the website page, not a robots.txt file"}
        blocks_all = bool(re.search(r"(?ims)user-agent:\s*\*.*?^\s*disallow:\s*/\s*$", txt))
        return {"ok": True, "sitemaps": re.findall(r"(?im)^\s*sitemap:\s*(\S+)", txt), "blocks_all": blocks_all, "note": ""}
    except Exception as e:
        return {"ok": False, "sitemaps": [], "blocks_all": False, "note": f"not reachable ({type(e).__name__})"}


def check_sitemap(site, extra=()):
    for u in list(extra) + [site + "/sitemap.xml", site + "/sitemap_index.xml"]:
        try:
            r = requests.get(u, headers={"User-Agent": UA}, timeout=10)
            if r.status_code == 200 and re.search(r"<(urlset|sitemapindex)", r.text[:3000]):
                urls = re.findall(r"<loc>\s*(.*?)\s*</loc>", r.text)
                return {"ok": True, "url": u, "urls": [norm(x) for x in urls]}
        except Exception:
            continue
    return {"ok": False, "url": site + "/sitemap.xml", "urls": []}


def check_redirects(site):
    p = urlparse(site)
    bare = p.netloc.replace("www.", "")
    out = []
    for variant in (f"http://{bare}/", f"http://www.{bare}/", f"https://{bare}/"):
        try:
            r = requests.get(variant, headers={"User-Agent": UA}, timeout=10, allow_redirects=True)
            out.append({"from": variant, "to": r.url, "hops": len(r.history),
                        "codes": [h.status_code for h in r.history], "status": r.status_code})
        except Exception as e:
            out.append({"from": variant, "to": "", "hops": 0, "codes": [], "status": None, "error": type(e).__name__})
    return out


def pagespeed(url, key=""):
    try:
        params = {"url": url, "strategy": "mobile", "category": "performance"}
        if key:
            params["key"] = key
        r = requests.get("https://www.googleapis.com/pagespeedonline/v5/runPagespeed", params=params, timeout=90)
        d = r.json()
        lh = d.get("lighthouseResult", {})
        a = lh.get("audits", {})
        field = (d.get("loadingExperience") or {}).get("metrics", {})
        return {"url": url, "score": round((lh.get("categories", {}).get("performance", {}).get("score") or 0) * 100),
                "LCP": a.get("largest-contentful-paint", {}).get("displayValue", "–"),
                "CLS": a.get("cumulative-layout-shift", {}).get("displayValue", "–"),
                "TBT": a.get("total-blocking-time", {}).get("displayValue", "–"),
                "Field LCP": f"{field['LARGEST_CONTENTFUL_PAINT_MS']['percentile'] / 1000:.1f} s"
                if "LARGEST_CONTENTFUL_PAINT_MS" in field else "no field data",
                "error": d.get("error", {}).get("message", "")[:120]}
    except Exception as e:
        return {"url": url, "score": None, "error": f"{type(e).__name__}"}


# ═══════════════════════════════════════ rules ═══════════════════════════════════════
def add(issues, sev, cat, page, issue, evidence, fix):
    issues.append({"Severity": sev, "Category": cat, "Page": page, "Issue": issue, "Evidence": evidence, "Fix": fix})


def page_rules(p, issues):
    u, d = p["url"], p.get("dom")
    if p.get("soft404"):
        add(issues, "High", "Technical", u, "Broken page (soft 404)",
            "Server returns 200 but the page shows the 'not found' view", "Fix or remove every link to this URL, or restore the page.")
        return
    if not d:
        add(issues, "High", "Technical", u, "Page could not be rendered", p.get("render_error", ""), "Check the page loads in a browser.")
        return
    t = d["title"]
    if not t:
        add(issues, "Critical", "On-page", u, "Missing title tag", "No <title> after rendering", "Set a unique title with Angular's Title service on this route.")
    elif len(t) > 60:
        add(issues, "Medium", "On-page", u, "Title too long", f"{len(t)} chars: {t[:70]}", "Keep titles 50–60 characters, keyword first.")
    elif len(t) < 30:
        add(issues, "Medium", "On-page", u, "Title too short", f"{len(t)} chars: {t}", "Expand to 50–60 characters with the main keyword and brand.")
    if d["desc"] is None or d["desc"] == "":
        add(issues, "High", "On-page", u, "Missing meta description", "No <meta name='description'>", "Add a 140–158 character description with Angular's Meta service.")
    elif len(d["desc"]) > 160:
        add(issues, "Low", "On-page", u, "Meta description too long", f"{len(d['desc'])} chars", "Trim to 140–158 characters.")
    elif len(d["desc"]) < 70:
        add(issues, "Low", "On-page", u, "Meta description too short", f"{len(d['desc'])} chars: {d['desc'][:80]}", "Expand to 140–158 characters with a clear benefit and CTA.")
    h1s = [h for lvl, h in d["headings"] if lvl == 1]
    if not h1s:
        add(issues, "High", "On-page", u, "Missing H1", "No <h1> on the rendered page", "Add one H1 that states the page topic with the main keyword.")
    elif len(h1s) > 1:
        add(issues, "Medium", "On-page", u, "Multiple H1 tags", f"{len(h1s)} H1s: " + " | ".join(h1s[:3])[:150], "Keep one H1; change the others to H2.")
    levels = [lvl for lvl, _ in d["headings"]]
    skips = sorted({f"H{a}→H{b}" for a, b in zip(levels, levels[1:]) if b - a > 1})
    if skips:
        add(issues, "Low", "On-page", u, "Heading levels skipped", ", ".join(skips), "Use headings in order (H1 → H2 → H3).")
    if not any(lvl == 2 for lvl in levels) and d["words"] > 250:
        add(issues, "Low", "On-page", u, "No H2 subheadings", f"{d['words']} words without H2", "Break content into H2 sections.")
    if d["main_words"] < 250 and not re.search(r"(contact|login|register|privacy|terms|cookie|thank)", u, re.I):
        add(issues, "Medium", "Content", u, "Thin content", f"{d['main_words']} words in main content", "Add useful, specific content (aim 500+ words on key pages).")
    no_alt = [i["src"].split("/")[-1][:60] for i in d["images"] if (i["alt"] is None) and not i["aria_hidden"] and i["role"] != "presentation"]
    if no_alt:
        add(issues, "Medium", "Images", u, "Images missing alt text", f"{len(no_alt)}: " + ", ".join(no_alt[:5]), "Add descriptive alt text (alt=\"\" only for decorative images).")
    if "noindex" in d["robots"] or "noindex" in (p["raw"].get("x_robots") or "").lower():
        add(issues, "Critical", "Indexing", u, "Page set to noindex", d["robots"] or p["raw"].get("x_robots"), "Remove noindex if this page should appear in Google.")
    can = d["canonical"]
    if not can:
        add(issues, "Medium", "Indexing", u, "Missing canonical tag", "No <link rel='canonical'>", "Add a self-referencing canonical URL on every page.")
    elif norm(urljoin(u, can)) != norm(p["final"]) and host_of(urljoin(u, can)) == host_of(u):
        add(issues, "Medium", "Indexing", u, "Canonical points to a different URL", can, "Make the canonical match this page's own URL unless it is a duplicate.")
    elif host_of(urljoin(u, can)) != host_of(u):
        add(issues, "High", "Indexing", u, "Canonical points to another domain", can, "Use your own domain in the canonical tag.")
    if not d["lang"]:
        add(issues, "Low", "Technical", u, "Missing html lang", "<html> has no lang attribute", "Set lang=\"en-GB\" in index.html.")
    if not d["viewport"]:
        add(issues, "High", "Technical", u, "Missing viewport meta", "No mobile viewport tag", "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">.")
    if d["schema_errors"]:
        add(issues, "High", "Schema", u, "Invalid JSON-LD", "; ".join(d["schema_errors"][:2]), "Fix the JSON syntax (validate at validator.schema.org).")
    if not d["og"]["title"] or not d["og"]["image"]:
        miss = [k for k in ("title", "description", "image") if not d["og"][k]]
        add(issues, "Low", "Social", u, "Open Graph tags missing", "Missing og:" + ", og:".join(miss), "Add og:title, og:description and og:image for better link previews.")
    if d["insecure"]:
        add(issues, "Medium", "Technical", u, "Insecure (http) resources", ", ".join(d["insecure"][:3]), "Load every resource over https.")
    generic = [l["anchor"] for l in d["internal"] if GENERIC_ANCHOR.match(l["anchor"] or "")]
    if generic:
        add(issues, "Low", "Links", u, "Generic anchor text", ", ".join(sorted(set(generic))[:5]), "Use descriptive link text (e.g. '11+ mock exams in Kent').")
    if p["raw"].get("status") and p["raw"]["status"] >= 400:
        add(issues, "Critical", "Technical", u, f"HTTP {p['raw']['status']} error", f"Server returned {p['raw']['status']}", "Restore the page or 301-redirect it, and update links.")
    if len(p["raw"].get("chain") or []) > 2:
        add(issues, "Medium", "Technical", u, "Redirect chain", " → ".join(p["raw"]["chain"])[:200], "Link straight to the final URL (one redirect at most).")
    if p["raw"].get("ms") and p["raw"]["ms"] > 2500:
        add(issues, "Low", "Speed", u, "Slow server response", f"{p['raw']['ms']} ms", "Check hosting, caching and CDN.")


def schema_rules(pages, issues, home):
    for p in pages:
        d = p.get("dom")
        if not d or p.get("soft404"):
            continue
        types = set(d["schema"])
        if p["url"] == home and not types & {"Organization", "EducationalOrganization", "LocalBusiness", "ProfessionalService"}:
            add(issues, "High", "Schema", p["url"], "Homepage has no organisation schema", "No Organization / EducationalOrganization / LocalBusiness JSON-LD",
                "Add EducationalOrganization (name, url, logo, address, telephone, sameAs) on the homepage.")
        if COURSE_URL.search(urlparse(p["url"]).path) and "Course" not in types and p["url"] != home:
            add(issues, "Medium", "Schema", p["url"], "Course page without Course schema", "No Course JSON-LD", "Add Course schema (name, description, provider, offers).")
        faq_like = sum(1 for lvl, h in d["headings"] if h.strip().endswith("?"))
        if faq_like >= 3 and "FAQPage" not in types:
            add(issues, "Low", "Schema", p["url"], "FAQ content without FAQPage schema", f"{faq_like} question headings", "Add FAQPage JSON-LD for the questions and answers.")
        if urlparse(p["url"]).path.count("/") >= 2 and "BreadcrumbList" not in types:
            add(issues, "Low", "Schema", p["url"], "No breadcrumb schema", urlparse(p["url"]).path, "Add BreadcrumbList JSON-LD on inner pages.")


def site_rules(ctx, pages, issues):
    site = ctx["site"]
    if not ctx["robots"]["ok"]:
        add(issues, "High", "Indexing", site + "/robots.txt", "No real robots.txt", ctx["robots"]["note"],
            "Add src/robots.txt (User-agent: * / Allow: / / Sitemap: …) and include it in angular.json assets.")
    elif ctx["robots"]["blocks_all"]:
        add(issues, "Critical", "Indexing", site + "/robots.txt", "robots.txt blocks the whole site", "Disallow: / for all bots", "Remove 'Disallow: /'.")
    if not ctx["sitemap"]["ok"]:
        add(issues, "High", "Indexing", ctx["sitemap"]["url"], "No XML sitemap", "URL does not return a <urlset> XML file",
            "Generate sitemap.xml with every public page and reference it in robots.txt.")
    else:
        crawled = {p["url"] for p in pages if not p.get("soft404")}
        missing = [u for u in crawled if u not in set(ctx["sitemap"]["urls"])]
        if missing:
            add(issues, "Medium", "Indexing", ctx["sitemap"]["url"], "Pages missing from sitemap", f"{len(missing)}: " + ", ".join(m.replace(site, "") for m in missing[:6]),
                "Add every public page to the sitemap.")
    for r in ctx["redirects"]:
        if r.get("to") and norm(r["to"]) != norm(site + "/"):
            add(issues, "High", "Technical", r["from"], "Domain variant does not redirect to the main site", f"{r['from']} → {r['to']}",
                f"301-redirect every variant to {site}/.")
        elif r.get("codes") and any(c == 302 for c in r["codes"]):
            add(issues, "Medium", "Technical", r["from"], "Temporary (302) redirect to main domain", f"codes {r['codes']}", "Use a permanent 301 redirect.")
    # rendering (Angular SSR) check
    rendered = [p for p in pages if p.get("dom") and not p.get("soft404")]
    if rendered:
        empty_raw = [p for p in rendered if p["raw"].get("raw_words", 0) < 0.2 * max(1, p["dom"]["words"])]
        if len(empty_raw) >= max(1, len(rendered) // 2):
            add(issues, "Critical", "Rendering", site, "Content only appears after JavaScript (no SSR/prerendering)",
                f"{len(empty_raw)}/{len(rendered)} pages: raw HTML has <20% of the rendered words",
                "Enable Angular SSR or prerendering (ng add @angular/ssr) so Google and AI crawlers get full HTML instantly.")
        same_title = [p for p in rendered if p["raw"].get("raw_title") and p["raw"]["raw_title"] != p["dom"]["title"]]
        if len(same_title) >= max(1, len(rendered) // 2):
            add(issues, "High", "Rendering", site, "Titles only change after JavaScript",
                f"Raw HTML title is '{rendered[0]['raw'].get('raw_title')}' on every page", "SSR/prerendering fixes this; until then Google must render JS to see titles.")
    # duplicates
    for field, label, sev in (("title", "Duplicate title", "High"), ("desc", "Duplicate meta description", "Medium")):
        seen = {}
        for p in rendered:
            v = (p["dom"].get(field) or "").strip().lower()
            if v:
                seen.setdefault(v, []).append(p["url"])
        for v, urls in seen.items():
            if len(urls) > 1:
                add(issues, sev, "On-page", urls[0], label, f"{len(urls)} pages share: '{v[:60]}' → " + ", ".join(u.replace(site, "") or "/" for u in urls[:5]),
                    "Write a unique value for each page.")
    # broken internal links + orphans
    status = {p["url"]: ("broken" if p.get("soft404") or (p["raw"].get("status") or 0) >= 400 else "ok") for p in pages}
    inbound = {p["url"]: 0 for p in pages}
    for p in rendered:
        for l in p["dom"]["internal"]:
            if l["url"] in inbound and l["url"] != p["url"]:
                inbound[l["url"]] += 1
            if status.get(l["url"]) == "broken":
                add(issues, "High", "Links", p["url"], "Broken internal link", f"'{l['anchor'] or '(no text)'}' → {l['url'].replace(site, '')}",
                    "Update the link to a live page or remove it.")
    for u, n in inbound.items():
        if n == 0 and u != norm(site + "/") and status.get(u) == "ok":
            add(issues, "Medium", "Links", u, "Orphan page (no internal links point here)",
                "no normal <a href> link to it on any audited page",
                "Link to this page with <a routerLink> from the menu, footer or related pages (links inside closed menus or buttons don't count for Google).")
    for e in ctx.get("external_broken", []):
        st_ = str(e["status"])
        if st_ in ("404", "410"):
            add(issues, "Medium", "Links", e["page"], "Broken external link", f"→ {e['url']} ({st_})", "Update or remove the link.")
        else:   # blocked bots, timeouts, SSL or connection errors from the audit server: not proof the link is dead
            add(issues, "Low", "Links", e["page"], "External link could not be verified", f"→ {e['url']} ({st_})",
                "Open it in a browser; update it only if it is really dead (many sites block automated checks).")
    for s in ctx.get("speed", []):
        if s.get("score") is not None and s["score"] == 0 and not re.search(r"\d", str(s.get("LCP") or "")):
            continue                                           # PageSpeed returned no measurement
        if s.get("score") is not None and s["score"] < 50:
            add(issues, "High", "Speed", s["url"], "Poor mobile performance", f"PageSpeed {s['score']}/100 · LCP {s['LCP']} · CLS {s['CLS']}",
                "Reduce JS bundle size, lazy-load images, preload the hero image, enable compression.")
        elif s.get("score") is not None and s["score"] < 90:
            add(issues, "Medium", "Speed", s["url"], "Mobile performance needs work", f"PageSpeed {s['score']}/100 · LCP {s['LCP']}", "Optimise LCP image and JS.")


REQUIRED_PROPS = {"EducationalOrganization": ["name", "url", "logo"], "Organization": ["name", "url", "logo"],
                  "LocalBusiness": ["name", "address", "telephone"], "Course": ["name", "description", "provider"],
                  "FAQPage": ["mainEntity"], "BreadcrumbList": ["itemListElement"], "Article": ["headline", "author", "datePublished"]}


def _shingles(text, n=5):
    w = re.findall(r"[a-z0-9']+", text.lower())
    return {" ".join(w[i:i + n]) for i in range(max(0, len(w) - n + 1))}


def deep_rules(ctx, pages, issues, home):
    site = ctx["site"]
    live = [p for p in pages if p.get("dom") and not p.get("soft404")]
    urls = {p["url"] for p in live}
    # click depth from the homepage (pages Google reaches late get crawled less)
    graph = {p["url"]: [l["url"] for l in p["dom"]["internal"] if l["url"] in urls] for p in live}
    depth, frontier = {home: 0}, [home]
    while frontier:
        nxt = []
        for u in frontier:
            for v in graph.get(u, []):
                if v not in depth:
                    depth[v] = depth[u] + 1
                    nxt.append(v)
        frontier = nxt
    for p in live:
        p["depth"] = depth.get(p["url"])
        if p["depth"] is not None and p["depth"] > 3:
            add(issues, "Medium", "Links", p["url"], "Page is more than 3 clicks from the homepage", f"click depth {p['depth']}",
                "Link to it from the menu, footer or a hub page so it is reachable in 3 clicks.")
    inbound = {u: 0 for u in urls}
    for u, outs in graph.items():
        for v in set(outs):
            if v != u:
                inbound[v] += 1
    for p in live:
        p["inbound"] = inbound.get(p["url"], 0)
        if p["inbound"] == 1 and p["url"] != home:
            add(issues, "Low", "Links", p["url"], "Only one internal link points here", "1 internal link", "Add 2–3 contextual links from related pages.")
    # NAP consistency (local SEO): one phone number and one email across the site
    phones = {}
    emails = {}
    for p in live:
        for ph in p["dom"]["phones"]:
            phones.setdefault(ph, []).append(p["url"])
        for em in p["dom"]["emails"]:
            emails.setdefault(em, []).append(p["url"])
    if len(phones) > 1:
        add(issues, "Medium", "Local SEO", site, "Inconsistent phone numbers across the site",
            "; ".join(f"…{k[-6:]} on {len(v)} page(s)" for k, v in list(phones.items())[:4]),
            "Use one main phone number everywhere (header, footer, contact page and schema).")
    if not phones:
        add(issues, "Medium", "Local SEO", site, "No phone number found on any page", "No UK phone number in page text",
            "Show the phone number in the footer and on the contact page (and in LocalBusiness schema).")
    if len(emails) > 2:
        add(issues, "Low", "Local SEO", site, "Several different email addresses", ", ".join(list(emails)[:4]), "Keep one public contact email.")
    # near-duplicate content
    raw_sh = [(p["url"], _shingles(p["dom"]["main_text"])) for p in live if p["dom"]["main_words"] > 120]
    freq = {}
    for _, x in raw_sh:
        for g in x:
            freq[g] = freq.get(g, 0) + 1
    common = {g for g, c in freq.items() if c >= max(3, 0.3 * len(raw_sh))}
    sh = [(u, x - common) for u, x in raw_sh]
    sh = [(u, x) for u, x in sh if len(x) >= 60]                  # too little unique text to compare
    for i in range(len(sh)):
        for j in range(i + 1, len(sh)):
            a, b = sh[i][1], sh[j][1]
            if a and b:
                sim = len(a & b) / len(a | b)
                if sim > 0.8:
                    add(issues, "High", "Content", sh[j][0], "Near-duplicate content", f"{sim:.0%} the same as {sh[i][0].replace(site, '') or '/'}",
                        "These pages show almost the same page-specific text (header/footer already ignored). Give each page its own content, or check that the page loads its real content (e.g. blog posts).")
    # navigation that Google cannot follow (router links on buttons/divs, no href)
    js_only = {}
    for p in live:
        for l in p["dom"]["internal"]:
            if l.get("js_only"):
                js_only.setdefault(l["url"], p["url"])
    if js_only:
        add(issues, "High", "Links", site, "Navigation links Google cannot follow",
            f"{len(js_only)} page(s) linked only by clickable elements without href, e.g. " +
            ", ".join(u.replace(site, "") for u in list(js_only)[:4]),
            "Use <a routerLink=\"/page\"> (which outputs a real href) instead of routerLink/click on div, span or button.")
    # URL hygiene
    for p in live:
        path = urlparse(p["url"]).path
        probs = [x for x, bad in (("uppercase", path != path.lower()), ("underscores", "_" in path),
                                  ("over 100 characters", len(p["url"]) > 100), ("query parameters", bool(urlparse(p["url"]).query))) if bad]
        if probs:
            add(issues, "Low", "Technical", p["url"], "URL format", ", ".join(probs), "Use short, lowercase, hyphenated URLs without parameters.")
        if p["dom"]["empty_headings"]:
            add(issues, "Low", "On-page", p["url"], "Empty heading tags", f"{p['dom']['empty_headings']} empty heading(s)", "Remove empty headings or add text.")
        if "nofollow" in p["dom"]["robots"]:
            add(issues, "Medium", "Indexing", p["url"], "Page set to nofollow", p["dom"]["robots"], "Remove nofollow so link value flows to linked pages.")
        no_size = [i["src"].split("/")[-1][:40] for i in p["dom"]["images"] if not i["sized"]]
        if len(no_size) >= 2:
            add(issues, "Low", "Speed", p["url"], "Images without width/height (layout shift)", f"{len(no_size)}: " + ", ".join(no_size[:4]),
                "Set width and height (or aspect-ratio) on images to prevent layout shift (CLS).")
        for node in p["dom"]["schema_nodes"]:
            t = node.get("@type")
            t = t[0] if isinstance(t, list) else t
            missing = [k for k in REQUIRED_PROPS.get(t, []) if not node.get(k)]
            if missing:
                add(issues, "Medium", "Schema", p["url"], f"{t} schema missing required fields", "missing: " + ", ".join(missing),
                    f"Add {', '.join(missing)} to the {t} JSON-LD.")
    # heavy images (one request per unique image)
    for im in ctx.get("images", []):
        kb = im["kb"]
        if kb and kb > 300:
            add(issues, "Medium", "Speed", im["page"], "Large image file", f"{im['src'].split('/')[-1][:50]} · {kb:.0f} KB",
                "Compress and resize (aim under 150 KB) and serve WebP/AVIF.")
        elif kb and kb > 100 and not re.search(r"(webp|avif|svg)", im["type"] or im["src"], re.I):
            add(issues, "Low", "Speed", im["page"], "Image not in a modern format", f"{im['src'].split('/')[-1][:50]} · {kb:.0f} KB · {im['type']}",
                "Convert to WebP or AVIF.")


TYPE_WEIGHT = {"Critical": 22, "High": 7, "Medium": 2.5, "Low": 0.6}


def health_score(issues, n_pages=1):
    """Industry-style site health: each issue TYPE counts once, scaled by the share of pages it affects
    (an issue on 1 page of 80 costs far less than one on every page). Score never collapses to 0 from repeats."""
    by_type = {}
    for i in issues:
        by_type.setdefault((i["Severity"], i["Issue"]), set()).add(i["Page"])
    n = max(1, n_pages)
    d = 0.0
    for (sev, _), pages in by_type.items():
        share = min(1.0, len(pages) / n)
        d += TYPE_WEIGHT[sev] * (0.35 + 0.65 * share)
    return int(round(100 * math.exp(-d / 70)))


def issue_groups(res):
    """One row per issue type: how many pages, what share of the site, the fix."""
    n = max(1, sum(1 for p in res["pages"] if not p.get("soft404")))
    g = {}
    for i in res["issues"]:
        r = g.setdefault(i["Issue"], {"Severity": i["Severity"], "Issue": i["Issue"], "Category": i["Category"],
                                      "Pages": set(), "Example": i["Evidence"], "Fix": i["Fix"],
                                      "Where to fix": i["Where to fix"], "Effort": i["Effort"], "Priority": i["Priority"]})
        r["Pages"].add(i["Page"])
    rows = []
    for r in g.values():
        k = len(r["Pages"])
        r["Pages affected"] = k
        r["% of site"] = f"{min(100, round(100 * k / n))}%"
        r["Pages"] = ", ".join(sorted(u.replace(res["site"], "") or "/" for u in r["Pages"]))[:400]
        rows.append(r)
    rows.sort(key=lambda r: (SEV_ORDER[r["Severity"]], -r["Pages affected"]))
    return rows


# where each fix lives in an Angular project, how hard it is, and how much it matters
FIX_MAP = {
    "Content only appears after JavaScript (no SSR/prerendering)": ("Dev", "Project: ng add @angular/ssr · app.config.server.ts · angular.json (prerender routes)", "ssr"),
    "Titles only change after JavaScript": ("Dev", "Project: SSR/prerendering (same fix as above)", "ssr"),
    "No real robots.txt": ("Quick", "src/robots.txt + angular.json → assets", "robots"),
    "No XML sitemap": ("Quick", "src/sitemap.xml + angular.json → assets (generated file below)", "sitemap"),
    "Missing title tag": ("Quick", "Route component .ts → SeoService.set({...})", "seo"),
    "Title too long": ("Quick", "Route component .ts → SeoService.set({ title })", "seo"),
    "Title too short": ("Quick", "Route component .ts → SeoService.set({ title })", "seo"),
    "Duplicate title": ("Quick", "Route component .ts → unique SeoService.set({ title })", "seo"),
    "Missing meta description": ("Quick", "Route component .ts → SeoService.set({ description })", "seo"),
    "Meta description too long": ("Quick", "Route component .ts → SeoService.set({ description })", "seo"),
    "Meta description too short": ("Quick", "Route component .ts → SeoService.set({ description })", "seo"),
    "Duplicate meta description": ("Quick", "Route component .ts → SeoService.set({ description })", "seo"),
    "Missing canonical tag": ("Quick", "SeoService (sets canonical for every route automatically)", "seo"),
    "Canonical points to a different URL": ("Quick", "SeoService canonical logic", "seo"),
    "Open Graph tags missing": ("Quick", "SeoService (og:title / og:description / og:image)", "seo"),
    "Missing H1": ("Quick", "Route component .html → add one <h1>", "h1"),
    "Multiple H1 tags": ("Quick", "Route component .html (or header/hero component) → keep one <h1>", "h1"),
    "Heading levels skipped": ("Quick", "Route component .html → fix heading order", "h1"),
    "Images missing alt text": ("Quick", "Component .html → <img alt=\"…\">", "alt"),
    "Navigation links Google cannot follow": ("Quick", "Header/menu/card component .html → use <a routerLink> instead of (click)/div", None),
    "Broken internal link": ("Quick", "Component .html that contains the link (header/footer if site-wide)", None),
    "Broken page (soft 404)": ("Quick", "app.routes.ts (route missing) or the template linking to it", None),
    "Homepage has no organisation schema": ("Quick", "Home component .ts → SeoService.schema(org)", "org"),
    "Course page without Course schema": ("Quick", "Course page component .ts → SeoService.schema(course)", "course"),
    "FAQ content without FAQPage schema": ("Quick", "Page component .ts → SeoService.schema(faq) (generated below)", "faq"),
    "Missing html lang": ("Quick", "src/index.html → <html lang=\"en-GB\">", "index"),
    "Missing viewport meta": ("Quick", "src/index.html", "index"),
    "Thin content": ("Medium", "Page content (use Content Studio to expand)", None),
    "Near-duplicate content": ("Medium", "Page content / canonical in SeoService", None),
    "Orphan page (no internal links point here)": ("Quick", "Header/footer or related page templates → add a link", None),
    "Page is more than 3 clicks from the homepage": ("Quick", "Navigation / hub page templates", None),
    "Inconsistent phone numbers across the site": ("Quick", "Header/footer/contact templates + schema", None),
    "No phone number found on any page": ("Quick", "Footer component .html", None),
    "Poor mobile performance": ("Dev", "Images, lazy loading, bundle size (angular.json budgets), preload hero image", None),
    "Large image file": ("Medium", "src/assets images → compress/convert to WebP", None),
}
IMPACT = {"Critical": 10, "High": 6, "Medium": 3, "Low": 1}
EFFORT_DIV = {"Quick": 1, "Medium": 1.6, "Dev": 2.2}


FIX_PREFIX = [("schema missing required fields", ("Quick", "Page component .ts → SeoService.schema(...) (add the missing fields)", None)),
              ("Broken external link", ("Quick", "Component .html that contains the link", None)),
              ("No H2 subheadings", ("Medium", "Route component .html → add H2 sections", None)),
              ("Only one internal link", ("Quick", "Related page templates → add contextual links", None)),
              ("Generic anchor text", ("Quick", "Component .html → descriptive link text", None)),
              ("Meta description", ("Quick", "Route component .ts → SeoService.set({ description })", "seo")),
              ("Title", ("Quick", "Route component .ts → SeoService.set({ title })", "seo")),
              ("Image", ("Medium", "src/assets images / component .html", None))]


def _fix_info(name):
    if name in FIX_MAP:
        return FIX_MAP[name]
    for key, val in FIX_PREFIX:
        if key.lower() in name.lower():
            return val
    return ("Medium", "See fix", None)


PRIVATE_PAGE = re.compile(r"/(basket|cart|checkout|forgot-password|reset-password|sign-?in|log-?in|sign-?up|register|account|my-|profile|payment)", re.I)


def drop_private(issues):
    """Login, basket and password pages are not meant to rank: keep only technical/link findings for them."""
    return [i for i in issues if not (PRIVATE_PAGE.search(urlparse(i["Page"]).path or "") and
                                      i["Category"] in ("On-page", "Content", "Schema", "Social", "Accessibility"))]


def enrich(issues, pages):
    live = max(1, sum(1 for p in pages if p.get("dom") and not p.get("soft404")))
    counts = {}
    for i in issues:
        counts[i["Issue"]] = counts.get(i["Issue"], 0) + 1
    for i in issues:
        effort, where, snip = _fix_info(i["Issue"])
        sitewide = counts[i["Issue"]] >= max(3, int(0.8 * live)) and i["Page"] not in ("",)
        i["Effort"] = effort
        i["Where to fix"] = ("Site-wide: shared code/service · " if sitewide else "") + where
        i["Snippet"] = snip or ""
        reach = 1 + math.log2(counts[i["Issue"]])
        i["Priority"] = round(IMPACT[i["Severity"]] * 10 + min(9.9, reach * 3 / EFFORT_DIV[effort]), 1)
    return issues


def page_scores(pages, issues):
    per = {}
    for i in issues:
        per.setdefault(i["Page"], []).append(i)
    for p in pages:
        ded = sum({"Critical": 25, "High": 10, "Medium": 4, "Low": 1}[i["Severity"]] for i in per.get(p["url"], []))
        p["score"] = 0 if p.get("soft404") else int(round(100 * math.exp(-ded / 60)))
        p["issue_count"] = len(per.get(p["url"], []))


# ═══════════════════════════════════════ ready-to-paste fixes (Angular) ═══════════════════════════════════════
SEO_SERVICE = """// src/app/core/seo.service.ts  — one place for titles, meta, canonical, Open Graph and JSON-LD
import { Injectable, Inject } from '@angular/core';
import { DOCUMENT } from '@angular/common';
import { Meta, Title } from '@angular/platform-browser';

export interface SeoData { title: string; description: string; path: string; image?: string; }

@Injectable({ providedIn: 'root' })
export class SeoService {
  private base = '__SITE__';
  constructor(private title: Title, private meta: Meta, @Inject(DOCUMENT) private doc: Document) {}

  set(d: SeoData) {
    const url = this.base + d.path;
    this.title.setTitle(d.title);
    this.meta.updateTag({ name: 'description', content: d.description });
    this.meta.updateTag({ property: 'og:title', content: d.title });
    this.meta.updateTag({ property: 'og:description', content: d.description });
    this.meta.updateTag({ property: 'og:url', content: url });
    this.meta.updateTag({ property: 'og:image', content: d.image ?? this.base + '/assets/og-image.jpg' });
    let link = this.doc.querySelector<HTMLLinkElement>('link[rel="canonical"]');
    if (!link) { link = this.doc.createElement('link'); link.rel = 'canonical'; this.doc.head.appendChild(link); }
    link.href = url;
  }

  schema(id: string, data: object) {            // call once per JSON-LD block, e.g. schema('faq', {...})
    let s = this.doc.getElementById('ld-' + id) as HTMLScriptElement | null;
    if (!s) { s = this.doc.createElement('script'); s.type = 'application/ld+json'; s.id = 'ld-' + id; this.doc.head.appendChild(s); }
    s.text = JSON.stringify(data);
  }
}"""


def robots_txt(site):
    return f"User-agent: *\nAllow: /\n\nSitemap: {site}/sitemap.xml\n"


def sitemap_xml(res):
    today = dt.date.today().isoformat()
    urls = [p["url"] for p in res["pages"] if p.get("dom") and not p.get("soft404")
            and "noindex" not in p["dom"]["robots"]]
    body = "\n".join(f"  <url><loc>{u}</loc><lastmod>{today}</lastmod></url>" for u in sorted(set(urls)))
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{body}\n</urlset>\n'


def assets_snippet():
    return """// angular.json → projects.<app>.architect.build.options.assets
"assets": [
  "src/favicon.ico",
  "src/assets",
  "src/robots.txt",
  "src/sitemap.xml"
]"""


def ssr_snippet(res):
    routes = sorted({urlparse(p["url"]).path or "/" for p in res["pages"] if p.get("dom") and not p.get("soft404")})
    return ("# 1) add server-side rendering + prerendering (Angular 17+)\nng add @angular/ssr\n\n"
            "# 2) angular.json → build options: prerender the public routes\n\"prerender\": {\n  \"routesFile\": \"routes.txt\"\n}\n\n"
            "# 3) routes.txt (generated from this audit)\n" + "\n".join(routes))


def org_schema(site, brand):
    return {"@context": "https://schema.org", "@type": "EducationalOrganization", "name": brand, "url": site + "/",
            "logo": site + "/assets/logo.png", "telephone": "+44 …", "email": "…",
            "address": {"@type": "PostalAddress", "addressCountry": "GB", "addressLocality": "…"},
            "sameAs": ["https://www.facebook.com/…", "https://www.instagram.com/…"]}


def course_schema(p, site, brand):
    d = p["dom"]
    return {"@context": "https://schema.org", "@type": "Course", "name": (d["title"].split("|")[0]).strip(),
            "description": d["desc"] or "…", "provider": {"@type": "EducationalOrganization", "name": brand, "sameAs": site + "/"}}


def faq_schema(p):
    return {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in p["dom"]["faqs"]]}


def page_fix_code(p, page_issues, site, brand):
    """Ready-to-paste Angular code for one page, built from what the audit found on it."""
    d = p.get("dom") or {}
    path = urlparse(p["url"]).path or "/"
    if p.get("soft404") or not d:
        linked = [i["Evidence"] for i in page_issues] or ["(see Links tab)"]
        return (f"// {path} does not exist (the site shows a 'not found' page).\n"
                f"// Either remove the links pointing here, or add the route in app.routes.ts:\n"
                f"// {{ path: '{path.strip('/')}', component: YourPageComponent }}\n// Found via: {linked[0][:120]}")
    t = d.get("title", "")
    desc = d.get("desc") or ""
    names = {i["Issue"] for i in page_issues}
    title_hint = t if 30 <= len(t) <= 60 else (t[:57].rsplit(" ", 1)[0] if len(t) > 60 else (t if brand.lower() in t.lower() else (t + " | " + brand))[:60])
    desc_hint = desc if 140 <= len(desc) <= 158 else "WRITE 140–158 CHARACTERS: who it is for, the benefit, and a call to action."
    lines = [f"// Page {path} — paste in this route's component .ts (inject SeoService)",
             "constructor(private seo: SeoService) {}", "ngOnInit() {",
             f"  this.seo.set({{\n    title: {json.dumps(title_hint)},\n    description: {json.dumps(desc_hint)},\n    path: {json.dumps(path)}\n  }});"]
    if "Course page without Course schema" in names:
        lines.append(f"  this.seo.schema('course', {json.dumps(course_schema(p, site, brand), indent=2)});")
    if "FAQ content without FAQPage schema" in names and d.get("faqs"):
        lines.append(f"  this.seo.schema('faq', {json.dumps(faq_schema(p), indent=2)});")
    if "Homepage has no organisation schema" in names:
        lines.append(f"  this.seo.schema('org', {json.dumps(org_schema(site, brand), indent=2)});")
    lines.append("}")
    if "Images missing alt text" in names:
        lines.append("\n<!-- component .html: describe each image -->")
        for im in [i for i in d.get("images", []) if i["alt"] is None][:5]:
            lines.append(f'<img src="{im["src"].replace(site, "")}" alt="DESCRIBE THIS IMAGE">')
    if "Multiple H1 tags" in names:
        extra = [h for lvl, h in d.get("headings", []) if lvl == 1][1:]
        lines.append("\n<!-- component .html: keep one <h1>, change these to <h2> -->")
        lines += [f"<h2>{h}</h2>" for h in extra[:3]]
    return "\n".join(lines)


# ═══════════════════════════════════════ crawl orchestration ═══════════════════════════════════════
def run_audit(kit, limit, check_external, check_speed, ui, extra_urls=()):
    cfg = kit.cfg
    site = cfg.SITE_URL.rstrip("/")
    site_host = host_of(site)
    home = norm(site + "/")
    extra_urls = [norm(u if u.startswith("http") else f"{site}/{u.strip().lstrip('/')}") for u in extra_urls if u.strip()]
    t0 = time.time()
    ok, info = browser_available()
    ui.stage("discover", "active", 3)
    ui.log("Checking robots.txt, sitemap and domain redirects…")
    pool = cf.ThreadPoolExecutor(max_workers=6)
    robots_f = pool.submit(check_robots, site)
    redirects_f = pool.submit(check_redirects, site)
    speed_f = None
    key = ""
    if check_speed:
        try:
            key = str(st.secrets.get("PSI_API_KEY", ""))
        except Exception:
            pass
        speed_f = [pool.submit(pagespeed, home, key)]
    robots = robots_f.result()
    sitemap = check_sitemap(site, robots["sitemaps"])
    ui.log("Reading the Angular build for every route and link…")
    from_bundle, _ = bundle_paths(site, ui.log)
    seeds = [home] + sitemap["urls"] + extra_urls
    try:
        seeds += [norm(p["url"]) for p in kit.rs.site_pages()]
    except Exception:
        pass
    seeds = [u for u in dict.fromkeys(seeds) if host_of(u) == site_host]
    guessed = {u for u in from_bundle if u not in seeds}
    seeds += [u for u in from_bundle if u in guessed]
    ui.log(f"Discovery: robots.txt {'found' if robots['ok'] else 'missing'}, sitemap {'found' if sitemap['ok'] else 'missing'}, "
           f"{len(seeds)} starting URLs")
    ui.stage("discover", "done", 10)

    ui.stage("render", "active")
    if not ok:
        ui.log(f"Real browser unavailable ({info}) · auditing raw HTML only")
    renderers, lock = [], threading.Lock()
    local = threading.local()

    def get_renderer():
        if not getattr(local, "r", None):
            local.r = Renderer()
            with lock:
                renderers.append(local.r)
        return local.r

    def audit_url(u):
        raw = raw_fetch(u)
        page = {"url": u, "raw": raw, "final": raw.get("final", u)}
        if ok and raw.get("status") and raw["status"] < 400 and "html" in raw.get("ctype", ""):
            try:
                res = get_renderer().render(u)
                if res.get("ok"):
                    page["fast"] = res.get("fast", False)
                    page["dom"] = parse_page(res["html"], u, site_host)
                    known = {l["url"] for l in page["dom"]["internal"] + page["dom"]["external"]}
                    for href, text in res.get("links", []):
                        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
                            continue
                        absu = norm(urljoin(u, href))
                        if absu not in known and host_of(absu) == site_host:
                            known.add(absu)
                            page["dom"]["internal"].append({"url": absu, "anchor": text, "nofollow": False, "js_only": True})
                    page["final"] = res.get("final_url", page["final"])
                    page["render_ms"] = res["ms"]
                else:
                    page["render_error"] = res.get("error")
            except Exception as e:
                page["render_error"] = f"{type(e).__name__}: {str(e)[:100]}"
        elif not ok and raw.get("status") and raw["status"] < 400:
            try:
                r = requests.get(u, headers={"User-Agent": UA}, timeout=12)
                page["dom"] = parse_page(r.text, u, site_host)
            except Exception:
                pass
        return page

    # soft-404 fingerprint: how the site renders a URL that cannot exist
    probe = norm(f"{site}/{''.join(random.choices(string.ascii_lowercase, k=10))}-sx-404-check")
    probe_page = audit_url(probe)
    probe_sig = (probe_page.get("dom") or {}).get("text_sig")
    probe_title = (probe_page.get("dom") or {}).get("title")
    home_page = audit_url(home)
    if probe_sig and (home_page.get("dom") or {}).get("text_sig") == probe_sig:
        ui.log("Missing pages look identical to the homepage · broken-page detection uses 'not found' wording only")
        probe_sig = probe_title = None
    if probe_page["raw"].get("status") == 200:
        ui.log("Server returns 200 for missing pages (normal for Angular) · using rendered 'not found' view to detect broken links")

    pages, queue, seen = [], list(seeds), set(seeds)
    skipped_guess = 0
    workers = cf.ThreadPoolExecutor(max_workers=2 if ok else 6)   # 2 Chromes: fits Streamlit Cloud memory
    try:
        while queue and len(pages) < limit:
            batch = queue[: min(len(queue), limit - len(pages), 6)]
            queue = queue[len(batch):]
            for page in workers.map(lambda u: home_page if u == home else audit_url(u), batch):
                d = page.get("dom")
                if page["url"] == home:
                    pass                                         # the homepage is never a 'not found' page
                elif d and probe_sig and (d["text_sig"] == probe_sig or
                                        (d["title"] == probe_title and NOT_FOUND_TEXT.search(d["text_head"]))):
                    page["soft404"] = True
                elif ok and d and d["words"] < 80 and NOT_FOUND_TEXT.search(d["text_head"]):
                    page["soft404"] = True
                elif d and (any(re.search(r"(^|[/_-])404[._-]", im["src"].rsplit("/", 1)[-1] + ".") for im in d.get("images", []))
                            or re.search(r"\b404\b", d.get("title", "") + " " + " ".join(h for _, h in d.get("headings", [])[:3]))):
                    page["soft404"] = True
                if page["url"] in guessed and (page.get("soft404") or not d or
                                               (norm(page.get("final", page["url"])) == home and page["url"] != home)):
                    skipped_guess += 1
                    continue
                if page["url"] != home and norm(page.get("final", page["url"])) in {p["url"] for p in pages}:
                    continue                                    # redirected to a page already audited
                pages.append(page)
                if d and not page.get("soft404"):
                    for l in d["internal"]:
                        if l["url"] not in seen and not re.search(r"\.(pdf|jpg|jpeg|png|gif|svg|webp|zip|docx?)$", l["url"], re.I) \
                                and not SKIP_PATH.search(urlparse(l["url"]).path.lstrip("/")):
                            seen.add(l["url"])
                            queue.append(l["url"])
            ui.progress(len(pages), min(limit, len(pages) + len(queue)), pages[-1]["url"].replace(site, "") or "/")
    finally:
        workers.shutdown(wait=True)
        for r in renderers:
            r.close()
    not_crawled = len(queue)
    fast = sum(1 for p in pages if p.get("fast"))
    if fast:
        ui.log(f"Fast in-app navigation used for {fast} of {len(pages)} pages")
    if skipped_guess:
        ui.log(f"{skipped_guess} route(s) from the build lead nowhere (not public pages) · skipped")
    links_found = sum(len((p.get("dom") or {}).get("internal", [])) for p in pages)
    if len(pages) <= 2:
        ui.log("Very few pages found. The site's menu may use buttons without links, which Google cannot follow either. "
               "Add page paths in 'Extra pages' to audit them.")
    ui.log(f"Internal links seen: {links_found}")
    ui.log(f"Rendered {len(pages)} pages in {time.time() - t0:.0f}s" + (f" · {not_crawled} more URLs found (raise the page limit)" if not_crawled else ""))
    ui.stage("render", "done", 65)

    ui.stage("analyse", "active")
    ext_broken = []
    if check_external:
        ext = {}
        for p in pages:
            for l in (p.get("dom") or {}).get("external", []):
                ext.setdefault(l["url"], p["url"])
        def head(u):
            try:
                r = requests.head(u, headers={"User-Agent": UA}, timeout=5, allow_redirects=True)
                if r.status_code in (403, 405, 501):
                    r = requests.get(u, headers={"User-Agent": UA}, timeout=5, stream=True)
                return u, r.status_code
            except Exception as e:
                return u, type(e).__name__
        unverified = 0
        net = cf.ThreadPoolExecutor(max_workers=24)        # many slow external sites: check them all at once
        for u, code in net.map(head, list(ext)[:120]):
            h = host_of(u)
            if not isinstance(code, int):
                unverified += 1                                # timeout / blocked from this server ≠ broken
            elif code in (404, 410) or (code >= 500 and code not in (503, 520, 521, 522, 523, 524)):
                if not re.search(r"(facebook|instagram|linkedin|twitter|x\.com|google\.|youtube|tiktok|pinterest|wa\.me|whatsapp)", h):
                    ext_broken.append({"url": u, "page": ext[u], "status": code})
        net.shutdown(wait=False)
        ui.log(f"External links checked: {min(len(ext), 120)} · broken: {len(ext_broken)}"
               + (f" · {unverified} could not be reached from this server (not counted)" if unverified else ""))
    # image weights (one HEAD request per unique image)
    imgs = {}
    for p in pages:
        for im in (p.get("dom") or {}).get("images", []):
            imgs.setdefault(im["src"], p["url"])
    def img_head(u):
        try:
            r = requests.head(u, headers={"User-Agent": UA}, timeout=4, allow_redirects=True)
            kb = int(r.headers.get("Content-Length") or 0) / 1024
            return {"src": u, "page": imgs[u], "kb": kb, "type": r.headers.get("Content-Type", "")}
        except Exception:
            return {"src": u, "page": imgs[u], "kb": 0, "type": ""}
    with cf.ThreadPoolExecutor(max_workers=20) as ip:
        images = list(ip.map(img_head, list(imgs)[:80]))
    ui.log(f"Images measured: {len(images)}")
    ctx = {"site": site, "robots": robots, "sitemap": sitemap, "redirects": redirects_f.result(), "external_broken": ext_broken,
           "images": images}
    ui.stage("analyse", "done", 80)

    ui.stage("speed", "active")
    if speed_f:
        ui.log("Measuring mobile performance with Google PageSpeed…")
        try:
            wait_s = 60 if key else 25   # keyless PageSpeed often fails slowly
            ctx["speed"] = [f.result(timeout=wait_s) for f in speed_f]
        except Exception:
            ctx["speed"] = []
        good = [s for s in ctx["speed"] if s.get("score") is not None and not s.get("error")]
        ui.log(f"PageSpeed: {good[0]['score']}/100 mobile on the homepage" if good else
               "PageSpeed unavailable right now (Google limits keyless requests); add PSI_API_KEY in Secrets for reliable results")
    else:
        ctx["speed"] = []
    pool.shutdown(wait=False)
    ui.stage("speed", "done", 90)

    ui.stage("report", "active")
    issues = []
    for p in pages:
        page_rules(p, issues)
    schema_rules(pages, issues, home)
    site_rules(ctx, pages, issues)
    deep_rules(ctx, pages, issues, home)
    issues[:] = drop_private(issues)
    enrich(issues, pages)
    page_scores(pages, issues)
    issues.sort(key=lambda i: (SEV_ORDER[i["Severity"]], -i["Priority"], i["Issue"], i["Page"]))
    score = health_score(issues, sum(1 for p in pages if not p.get("soft404")))
    ui.log(f"Audit complete in {time.time() - t0:.0f}s · health {score}/100 · {len(issues)} findings", running=False)
    ui.stage("report", "done", 100)
    return {"site": site, "pages": pages, "issues": issues, "score": score, "ctx": ctx, "rendered": ok,
            "not_crawled": not_crawled, "when": dt.datetime.now().strftime("%d %b %Y, %H:%M"), "secs": round(time.time() - t0)}


# ═══════════════════════════════════════ report outputs ═══════════════════════════════════════
def pages_table(res):
    rows = []
    for p in res["pages"]:
        d = p.get("dom") or {}
        rows.append({"URL": p["url"].replace(res["site"], "") or "/", "Page score": p.get("score"), "Issues": p.get("issue_count", 0),
                     "Status": "soft 404" if p.get("soft404") else str(p["raw"].get("status")),
                     "Click depth": p.get("depth"), "Inbound links": p.get("inbound"),
                     "Title": d.get("title", ""), "Title len": len(d.get("title", "") or ""), "Description len": len(d.get("desc") or ""),
                     "H1": sum(1 for l, _ in d.get("headings", []) if l == 1), "Words": d.get("main_words", 0),
                     "Raw words (no JS)": p["raw"].get("raw_words", 0), "Images no alt": sum(1 for i in d.get("images", []) if i["alt"] is None),
                     "Schema": ", ".join(d.get("schema", [])), "Internal links": len(d.get("internal", [])),
                     "Canonical": d.get("canonical", ""), "Render ms": p.get("render_ms")})
    return pd.DataFrame(rows).sort_values("Page score", na_position="first")


def top_fixes(res, n=10):
    by = {}
    for i in res["issues"]:
        g = by.setdefault(i["Issue"], {"Issue": i["Issue"], "Severity": i["Severity"], "Effort": i["Effort"],
                                        "Where to fix": i["Where to fix"], "Fix": i["Fix"], "Pages": 0, "Priority": 0})
        g["Pages"] += 1
        g["Priority"] = max(g["Priority"], i["Priority"])
    return sorted(by.values(), key=lambda g: -g["Priority"])[:n]


def report_markdown(res, plan=None):
    iss = res["issues"]
    counts = {s: sum(1 for i in iss if i["Severity"] == s) for s in SEV_ORDER}
    md = [f"# Website audit: {res['site'].replace('https://', '')}",
          f"Audited {len(res['pages'])} pages on {res['when']} using a real Chrome browser.",
          "## Summary",
          f"- Health score: **{res['score']}/100**",
          f"- Issue types: {len(issue_groups(res))} ({counts['Critical'] + counts['High']} error and {counts['Medium'] + counts['Low']} warning instances across pages)",
          f"- robots.txt: {'present' if res['ctx']['robots']['ok'] else 'missing'} · XML sitemap: {'present' if res['ctx']['sitemap']['ok'] else 'missing'}"]
    md.append("## Top 10 fixes (highest impact first)")
    md.append("\n".join(f"{k}. **{g['Issue']}** ({g['Severity']}, {g['Pages']} page(s), effort: {g['Effort']}): {g['Fix']} "
                        f"Where: {g['Where to fix']}" for k, g in enumerate(top_fixes(res), 1)))
    if plan:
        md += ["## Priority fix plan", plan]
    for sev in ("Critical", "High", "Medium", "Low"):
        group = [i for i in iss if i["Severity"] == sev]
        if not group:
            continue
        md.append(f"## {sev} issues ({len(group)})")
        by_issue = {}
        for i in group:
            by_issue.setdefault(i["Issue"], []).append(i)
        for name, items in by_issue.items():
            md.append(f"### {name} ({len(items)})")
            md.append(f"Fix: {items[0]['Fix']}")
            for i in items[:12]:
                md.append(f"- {i['Page'].replace(res['site'], '') or '/'}: {i['Evidence']}")
            if len(items) > 12:
                md.append(f"- …and {len(items) - 12} more (see CSV)")
    md.append("## Pages audited")
    for p in res["pages"][:80]:
        d = p.get("dom") or {}
        md.append(f"- {p['url'].replace(res['site'], '') or '/'}: {d.get('title', '')[:70]} ({d.get('main_words', 0)} words)")
    return "\n\n".join(md)


# ═══════════════════════════════════════ UI ═══════════════════════════════════════
ICONS = {"discover": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a14 14 0 0 1 0 18a14 14 0 0 1 0-18"/>',
         "render": '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
         "analyse": '<path d="M9 6h11"/><path d="M9 12h11"/><path d="M9 18h11"/><path d="m3 6 1.5 1.5L7 5"/><path d="m3 12 1.5 1.5L7 11"/><path d="m3 18 1.5 1.5L7 17"/>',
         "speed": '<path d="M12 14l4-4"/><path d="M3.3 19a10 10 0 1 1 17.4 0"/>',
         "report": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6"/><path d="M8 13h8"/><path d="M8 17h5"/>',
         "check": '<path d="M20 6 9 17l-5-5"/>', "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v5"/><path d="M12 16h.01"/>'}
STAGES = [("discover", "Discover", "robots, sitemap, routes"), ("render", "Render", "real Chrome · mobile view"),
          ("analyse", "Analyse", "rules and links"), ("speed", "Speed", "Core Web Vitals"), ("report", "Report", "score, fixes, PDF")]


def _icon(name, size=20):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            f'stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')


def _pipeline(states, progress=None, esc=lambda s: s):
    label = {"active": "In progress", "done": "Complete", "error": "Needs attention"}
    parts = []
    for i, (k, t, sub) in enumerate(STAGES):
        s = states.get(k, "idle")
        parts.append(f'<div class="sx-node {s}"><div class="sx-ic">{_icon("check" if s == "done" else "alert" if s == "error" else k)}</div>'
                     f'<div style="min-width:0"><div class="sx-nt">{t}</div><div class="sx-ns">{esc(label.get(s, sub))}</div></div></div>')
        if i < len(STAGES) - 1:
            nxt = STAGES[i + 1][0]
            link = "done" if s == "done" and states.get(nxt) in ("done", "active") else "flow" if s == "done" else ""
            parts.append(f'<div class="sx-link {link}"></div>')
    bar = f'<div class="sx-progress"><i style="width:{progress}%"></i></div>' if progress is not None else ""
    return f'<div class="sx-pipe">{"".join(parts)}</div>{bar}'


class UI:
    def __init__(self, kit, pipe_ph, log_ph, prog_ph):
        self.kit, self.pipe_ph, self.log_ph, self.prog_ph = kit, pipe_ph, log_ph, prog_ph
        self.states, self.lines, self.pct = {}, [], 0

    def stage(self, k, s, pct=None):
        self.states[k] = s
        if pct is not None:
            self.pct = pct
        self.pipe_ph.markdown(_pipeline(self.states, self.pct, self.kit.th.esc), unsafe_allow_html=True)

    def log(self, m, running=True):
        self.lines.append((self.kit.th.now(), m))
        self.log_ph.markdown(self.kit.th.activity(self.lines, running), unsafe_allow_html=True)

    def progress(self, done, total, current):
        pct = 10 + int(55 * done / max(1, total))
        self.stage("render", "active", pct)
        self.prog_ph.markdown(self.kit.th.card(f'<div style="font-size:13.5px;color:#C9D2E6">Rendering page <b>{done}</b> of about '
                                               f'<b>{total}</b><br><span style="color:#8C98B3">{self.kit.th.esc(current)}</span></div>',
                                               "Live crawl", live=True), unsafe_allow_html=True)


def _sev_chip(s):
    color = {"Critical": "#E5604D", "High": "#E9A23B", "Medium": "#5B7CFA", "Low": "#8C98B3"}[s]
    return color


def render(engine_ready, kit):
    live_tab, code_tab = st.tabs(["Live website", "Source code (GitHub)"])
    with live_tab:
        _render_live(engine_ready, kit)
    with code_tab:
        try:
            import panel2_code
            panel2_code.render(kit, st.session_state.get("p2"))
        except ImportError:
            st.info("Add panel2_code.py to the GitHub repo (next to streamlit_app.py) to enable the code audit.")


def _render_live(engine_ready, kit):
    th = kit.th
    S = st.session_state
    pipe_ph = st.empty()
    pipe_ph.markdown(_pipeline({k: "done" for k, *_ in STAGES} if S.get("p2") else {}, 100 if S.get("p2") else None, th.esc),
                     unsafe_allow_html=True)
    left, right = st.columns([4, 7], gap="large")
    with left:
        ok, info = browser_available()
        st.markdown('<div class="sx-label" style="margin:2px 0 8px">Audit settings</div>', unsafe_allow_html=True)
        limit = st.slider("Maximum pages", 10, 200, 80, 10, key="p2_limit")
        ext = st.checkbox("Check external links", value=True, key="p2_ext")
        spd = st.checkbox("Measure mobile speed (Google PageSpeed)", value=True, key="p2_speed")
        with st.expander("Extra pages (optional)"):
            st.text_area("One path or URL per line", key="p2_extra", height=110,
                                 placeholder="/11-plus-tuition\n/gcse-mock-exams\n/blog/how-to-prepare-for-11-plus")
            st.caption("Pages are found automatically from the site's code and links. Add any page here that was missed.")
        if not ok:
            d = browser_diagnostics()
            st.error("**Real browser is not running on this server, so only the homepage shell can be read.** "
                     f"Reason: {info}")
            st.markdown(
                "**Fix (2 minutes):** in GitHub open `packages.txt` and make sure it contains exactly these 3 lines:\n"
                "```\nfonts-dejavu-core\nchromium\nchromium-driver\n```\n"
                "and `requirements.txt` contains `selenium>=4.20`. Then in Streamlit: **Manage app → ⋮ → Reboot app**.")
            st.caption(f"Check · selenium: {d['selenium'] or 'missing'} · chromium: {d['chrome'] or 'missing'} · "
                       f"chromedriver: {d['driver'] or 'missing'}")
        go = st.button("Run full audit" if ok else "Run limited audit (no browser)", type="primary" if ok else "secondary",
                       width="stretch", key="p2_go")
        log_ph = st.empty()
        if S.get("p2") and not go:
            log_ph.markdown(th.activity(S.get("p2_log", []), running=False), unsafe_allow_html=True)
    with right:
        prog_ph = st.empty()
        if go:
            S.pop("p2", None)
            ui = UI(kit, pipe_ph, log_ph, prog_ph)
            try:
                S.p2 = run_audit(kit, limit, ext, spd, ui, extra_urls=(S.get('p2_extra') or '').splitlines())
            except Exception as e:
                ui.log(f"Stopped: {type(e).__name__}: {str(e)[:160]}", running=False)
                st.error(f"The audit stopped: {type(e).__name__}: {str(e)[:160]}. Please run it again.")
            S.p2_log = ui.lines
            prog_ph.empty()
        res = S.get("p2")
        if res:
            iss = res["issues"]
            c = {s: sum(1 for i in iss if i["Severity"] == s) for s in SEV_ORDER}
            grp = issue_groups(res)
            gt = {s_: sum(1 for g in grp if g["Severity"] == s_) for s_ in SEV_ORDER}
            st.markdown(th.kpis([(f"{res['score']}/100", "Site health", "ok" if res["score"] >= 80 else "warn"),
                                 (len(res["pages"]), "Pages audited", ""),
                                 (gt["Critical"] + gt["High"], f"Errors · {c['Critical'] + c['High']} on pages", "warn" if gt["Critical"] + gt["High"] else "ok"),
                                 (gt["Medium"] + gt["Low"], f"Warnings · {c['Medium'] + c['Low']} on pages", "")]), unsafe_allow_html=True)
            md = report_markdown(res, S.get("p2_plan"))
            pdf_bytes = kit.pdf.build_pdf(md, {"meta_title": "Sehyog website audit", "slug": "sehyog-website-audit"})
            d1, d2, d3 = st.columns(3)
            d1.download_button("Download PDF report", pdf_bytes, f"sehyog-audit-{dt.date.today()}.pdf", "application/pdf",
                               type="primary", width="stretch")
            d2.download_button("Issues (CSV)", pd.DataFrame(iss).to_csv(index=False), "sehyog-audit-issues.csv", "text/csv", width="stretch")
            d3.download_button("Pages (CSV)", pages_table(res).to_csv(index=False), "sehyog-audit-pages.csv", "text/csv", width="stretch")
            if not res["rendered"]:
                st.warning("This audit used raw HTML only because a real browser was not available. For an Angular site the "
                           "results will miss content that appears after JavaScript. Add chromium + chromium-driver to packages.txt.")
        elif not go:
            st.markdown(th.empty_state("Audit the whole website",
                                       "Discovers every page, renders it in a real browser like Google, and checks titles, "
                                       "descriptions, headings, schema, images, links, indexing, rendering and speed."),
                        unsafe_allow_html=True)
    if S.get("p2"):
        _results(kit, S.p2, engine_ready)


def audit_snapshot(res):
    return json.dumps({"site": res["site"], "when": res["when"], "score": res["score"],
                       "issues": [{k: i[k] for k in ("Severity", "Category", "Page", "Issue", "Evidence")} for i in res["issues"]]},
                      indent=1)


def _results(kit, res, engine_ready):
    th = kit.th
    S = st.session_state
    site = res["site"]
    brand = getattr(kit.cfg, "BRAND", "Sehyog Academy")
    iss = pd.DataFrame(res["issues"])
    short = lambda u: u.replace(site, "") or "/"
    tabs = st.tabs(["Top fixes", "Fix by page", "Code fixes", "All issues", "Pages", "Links", "Schema", "Rendering", "Speed",
                    "Compare", "AI fix plan"])

    with tabs[0]:                                   # what to do first
        if iss.empty:
            st.success("No issues found.")
        else:
            rows = ""
            for k, g in enumerate(top_fixes(res), 1):
                rows += (f'<div class="sx-check"><span class="s" style="background:rgba(91,124,250,.14);color:#8FB0FF;font-weight:700">{k}</span>'
                         f'<span><b>{th.esc(g["Issue"])}</b><br><span style="color:#8C98B3;font-size:12.5px">{th.esc(g["Where to fix"])}</span></span>'
                         f'<span class="d" style="text-align:right"><span style="color:{_sev_chip(g["Severity"])};font-weight:700">{g["Severity"].upper()}</span>'
                         f' · {g["Pages"]} page(s)<br>effort: {g["Effort"]}</span></div>')
            st.markdown(th.card(rows, "Top 10 fixes · highest impact first"), unsafe_allow_html=True)
            site_wide = iss[iss["Where to fix"].str.startswith("Site-wide")].drop_duplicates("Issue")
            if not site_wide.empty:
                st.markdown(th.card("".join(f'<div class="sx-check"><span>{th.esc(r.Issue)}</span><span class="d">{th.esc(r.Effort)} · {th.esc(r.Category)}</span></div>'
                                            for r in site_wide.itertuples()),
                                    "Fix once, solved everywhere · these affect almost every page"), unsafe_allow_html=True)
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**Findings by category**")
                st.bar_chart(iss.groupby("Category").size().sort_values(ascending=False))
            with c2:
                st.markdown("**Weakest pages**")
                pt = pages_table(res)[["URL", "Page score", "Issues"]].head(8)
                st.dataframe(pt, hide_index=True, width="stretch")

    with tabs[1]:                                   # page drill-down with code
        live = [p for p in res["pages"]]
        if live:
            labels = {f"{short(p['url'])}  ·  score {p.get('score', 0)}  ·  {p.get('issue_count', 0)} issue(s)": p for p in
                      sorted(live, key=lambda p: p.get("score", 0))}
            pick = st.selectbox("Page", list(labels), key="p2_page_pick")
            p = labels[pick]
            pi = [i for i in res["issues"] if i["Page"] == p["url"]]
            d = p.get("dom") or {}
            st.markdown(th.kpis([(f"{p.get('score', 0)}/100", "Page score", "ok" if p.get("score", 0) >= 80 else "warn"),
                                 (d.get("main_words", 0), "Words", ""), (p.get("depth", "–") if p.get("depth") is not None else "–", "Click depth", ""),
                                 (p.get("inbound", 0), "Internal links in", "")]), unsafe_allow_html=True)
            if pi:
                st.markdown(th.card(th.checklist([{"Check": f"[{i['Severity']}] {i['Issue']}", "Status": "Review",
                                                   "Detail": i["Evidence"][:90]} for i in pi]), "Issues on this page"), unsafe_allow_html=True)
                st.markdown("**Ready-to-paste fix for this page** (uses the SeoService from *Code fixes*)")
                st.code(page_fix_code(p, pi, site, brand), language="typescript", wrap_lines=True)
            else:
                st.success("No issues on this page.")

    with tabs[2]:                                   # project-level code + generated files
        st.markdown("**1 · SeoService** (create once, then call `seo.set()` in each route component)")
        st.code(SEO_SERVICE.replace("__SITE__", site), language="typescript")
        a, b = st.columns(2)
        with a:
            st.markdown("**2 · src/robots.txt**")
            st.code(robots_txt(site), language=None)
            st.download_button("Download robots.txt", robots_txt(site), "robots.txt", "text/plain", width="stretch")
        with b:
            st.markdown("**3 · src/sitemap.xml** (generated from the pages audited)")
            sm = sitemap_xml(res)
            st.code(sm[:900] + ("\n…" if len(sm) > 900 else ""), language="xml")
            st.download_button("Download sitemap.xml", sm, "sitemap.xml", "application/xml", width="stretch")
        st.markdown("**4 · angular.json assets** (so robots.txt and sitemap.xml are published)")
        st.code(assets_snippet(), language="json")
        if any(i["Category"] == "Rendering" for i in res["issues"]):
            st.markdown("**5 · Server-side rendering / prerendering** (the biggest SEO fix for an Angular site)")
            st.code(ssr_snippet(res), language="bash")
        st.markdown("**6 · Organisation schema for the homepage** (fill in the … values)")
        st.code(json.dumps(org_schema(site, brand), indent=2), language="json")

    with tabs[3]:
        if not iss.empty:
            st.markdown("**Issue types** · each problem once, with how much of the site it affects")
            gdf = pd.DataFrame(issue_groups(res))
            st.dataframe(gdf[["Severity", "Issue", "Pages affected", "% of site", "Example", "Fix", "Where to fix", "Effort", "Pages"]],
                         hide_index=True, width="stretch", height=420)
            st.markdown("**Every finding, page by page**")
            c1, c2 = st.columns(2)
            sev = c1.multiselect("Severity", list(SEV_ORDER), default=list(SEV_ORDER), key="p2_f_sev")
            cats = c2.multiselect("Category", sorted(iss["Category"].unique()), default=sorted(iss["Category"].unique()), key="p2_f_cat")
            view = iss[iss["Severity"].isin(sev) & iss["Category"].isin(cats)].copy()
            view["Page"] = view["Page"].map(short)
            st.dataframe(view[["Severity", "Category", "Page", "Issue", "Evidence", "Fix", "Where to fix", "Effort", "Priority"]],
                         hide_index=True, width="stretch", height=520)
    with tabs[4]:
        st.dataframe(pages_table(res), hide_index=True, width="stretch", height=520)
    with tabs[5]:
        links = iss[iss["Category"] == "Links"] if not iss.empty else iss
        if links.empty:
            st.success("No link problems found.")
        else:
            st.dataframe(links[["Severity", "Issue", "Page", "Evidence", "Fix"]].assign(Page=lambda x: x["Page"].map(short)),
                         hide_index=True, width="stretch")
        redir = pd.DataFrame(res["ctx"]["redirects"])
        if not redir.empty:
            st.markdown("**Domain redirects**")
            st.dataframe(redir, hide_index=True, width="stretch")
    with tabs[6]:
        rows = [{"URL": short(p["url"]), "Schema types": ", ".join((p.get("dom") or {}).get("schema", [])) or "none",
                 "FAQ questions found": len((p.get("dom") or {}).get("faqs", [])),
                 "JSON errors": len((p.get("dom") or {}).get("schema_errors", []))} for p in res["pages"] if not p.get("soft404")]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("Expected for Sehyog: EducationalOrganization on the homepage, Course on course pages, FAQPage where there are "
                   "FAQs, BreadcrumbList on inner pages. 'Fix by page' generates the exact JSON-LD for each page.")
    with tabs[7]:
        rows = [{"URL": short(p["url"]), "Words without JS": p["raw"].get("raw_words", 0),
                 "Words after JS": (p.get("dom") or {}).get("words", 0), "Raw title": p["raw"].get("raw_title", ""),
                 "Rendered title": (p.get("dom") or {}).get("title", "")} for p in res["pages"] if p.get("dom")]
        df = pd.DataFrame(rows)
        if not df.empty:
            share = (df["Words without JS"].sum() / max(1, df["Words after JS"].sum())) * 100
            (st.error if share < 20 else st.warning if share < 70 else st.success)(
                f"Without JavaScript, crawlers see about {share:.0f}% of your content. "
                + ("This is the most important fix: enable Angular SSR or prerendering (see Code fixes)." if share < 20 else ""))
            st.dataframe(df, hide_index=True, width="stretch")
    with tabs[8]:
        sp = res["ctx"].get("speed", [])
        if sp and any(s.get("score") is not None for s in sp):
            st.dataframe(pd.DataFrame(sp), hide_index=True, width="stretch")
        else:
            st.info("Speed was not measured in this run. Tick 'Measure mobile speed' (add PSI_API_KEY in Secrets for reliable results).")
    with tabs[9]:                                   # before / after
        st.caption("Download this audit (JSON) now. Next time, upload it here to see what was fixed and what is new.")
        st.download_button("Download this audit (JSON)", audit_snapshot(res), f"sehyog-audit-{dt.date.today()}.json",
                           "application/json", key="p2_json")
        up = st.file_uploader("Previous audit (JSON)", type="json", key="p2_prev")
        if up is not None:
            try:
                prev = json.load(up)
                key = lambda i: (i["Issue"], i["Page"])
                old = {key(i) for i in prev["issues"]}
                new = {key(i) for i in res["issues"]}
                fixed, added, still = old - new, new - old, old & new
                st.markdown(th.kpis([(f"{prev['score']} → {res['score']}", "Health score", "ok" if res["score"] >= prev["score"] else "warn"),
                                     (len(fixed), "Fixed", "ok"), (len(added), "New", "warn" if added else "ok"), (len(still), "Still open", "")]),
                            unsafe_allow_html=True)
                if fixed:
                    st.markdown("**Fixed since " + prev.get("when", "last audit") + "**")
                    st.dataframe(pd.DataFrame(sorted(fixed), columns=["Issue", "Page"]).assign(Page=lambda x: x["Page"].map(short)),
                                 hide_index=True, width="stretch")
                if added:
                    st.markdown("**New issues**")
                    st.dataframe(pd.DataFrame(sorted(added), columns=["Issue", "Page"]).assign(Page=lambda x: x["Page"].map(short)),
                                 hide_index=True, width="stretch")
            except Exception as e:
                st.error(f"Could not read that file: {e}")
    with tabs[10]:
        if S.get("p2_plan"):
            st.markdown(S.p2_plan)
        if st.button("Generate AI fix plan (Angular code included)", disabled=not engine_ready or iss.empty, key="p2_plan_btn"):
            brief = "\n".join(f"- [{g['Severity']}] {g['Issue']} ({g['Pages']} pages) · where: {g['Where to fix']} · fix: {g['Fix']}"
                              for g in top_fixes(res, 25))
            with st.spinner("Writing the fix plan…"):
                try:
                    plan, _ = kit.ai.ask(
                        f"Website: {site} (Angular single-page app, UK tuition provider).\nAudit findings (highest impact first):\n{brief}\n\n"
                        "Write a prioritised fix plan in Markdown: '### This week', '### Next 2 weeks', '### Later'. For each item: what to "
                        "change, why it matters for Google rankings, and the Angular file to edit. Be specific and concise; do not invent findings.",
                        system="You are a senior technical SEO engineer and Angular developer.", temperature=0.3, lite=True)
                    S.p2_plan = plan
                    st.rerun()
                except Exception as e:
                    st.error(f"Could not write the plan: {e}")
        st.caption("The plan is generated only from the findings above; check code before deploying.")

"""Source-code SEO audit for the Sehyog Angular project.

Reads the project from GitHub (read-only token in Secrets) or from an uploaded ZIP, checks every route and
template for SEO problems, and produces a ready-to-apply fix pack (changed files + .patch). Nothing is pushed to
GitHub: a developer reviews and applies the pack.
"""
import difflib
import io
import json
import os
import re
import zipfile
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st

TEXT_EXT = (".ts", ".html", ".json", ".txt", ".xml", ".md", ".mjs", ".js")
IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg")
SKIP_DIR = re.compile(r"(^|/)(node_modules|dist|\.angular|\.git|coverage|e2e|\.vscode|\.idea)(/|$)")
SEV_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}


def _secret(name, default=""):
    try:
        v = st.secrets.get(name)
        if v:
            return str(v).strip()
    except Exception:
        pass
    return os.environ.get(name, default).strip()


# ═══════════════════════════════════════ loading the project ═══════════════════════════════════════
def _from_zip_bytes(data):
    files, images = {}, {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        # strip the single top folder GitHub (and most zip tools) add
        tops = {n.split("/", 1)[0] for n in names}
        strip = len(tops) == 1 and all("/" in n for n in names)
        for n in names:
            rel = n.split("/", 1)[1] if strip else n
            if not rel or SKIP_DIR.search(rel):
                continue
            info = z.getinfo(n)
            low = rel.lower()
            if low.endswith(IMG_EXT):
                images[rel] = info.file_size
            elif low.endswith(TEXT_EXT) and info.file_size < 1_500_000:
                try:
                    files[rel] = z.read(n).decode("utf-8", "replace")
                except Exception:
                    pass
    return files, images


def load_from_github(repo, token, branch=""):
    repo = repo.replace("https://github.com/", "").strip("/").removesuffix(".git")
    url = f"https://api.github.com/repos/{repo}/zipball/{branch}" if branch else f"https://api.github.com/repos/{repo}/zipball"
    r = requests.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                   "X-GitHub-Api-Version": "2022-11-28"}, timeout=90)
    if r.status_code == 404:
        raise RuntimeError("Repository not found. Check GITHUB_REPO (owner/name) and that the token can read this repo.")
    if r.status_code in (401, 403):
        raise RuntimeError("GitHub refused the token. Create a new read-only token for this repository (see the guide).")
    r.raise_for_status()
    return _from_zip_bytes(r.content)


# ═══════════════════════════════════════ parsing Angular ═══════════════════════════════════════
def _find(files, pattern):
    rx = re.compile(pattern)
    return [p for p in files if rx.search(p)]


def _strip_comments(ts):
    ts = re.sub(r"/\*.*?\*/", "", ts, flags=re.S)
    return re.sub(r"(?<![:'\"])//[^\n]*", "", ts)


def _objects(src):
    """Yield (start, end, text) for every {...} object literal that contains a path: key (route definitions)."""
    for m in re.finditer(r"\bpath\s*:\s*(['\"`])", src):
        i = src.rfind("{", 0, m.start())
        if i < 0:
            continue
        depth, j = 0, i
        while j < len(src):
            c = src[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        yield i, j + 1, src[i:j + 1]


def parse_routes(files):
    """All route definitions in the project, with the component file that renders each one."""
    route_files = [p for p in files if p.endswith(".ts") and re.search(r"(routes|routing)[^/]*\.ts$", p)]
    if not route_files:
        route_files = [p for p in files if p.endswith(".ts") and "path:" in files[p] and
                       ("Routes" in files[p] or "RouterModule" in files[p])]
    routes, seen = [], set()
    for rf in route_files:
        src = files[rf]
        clean = _strip_comments(src)
        imports = {}
        for m in re.finditer(r"import\s*\{([^}]+)\}\s*from\s*['\"]([^'\"]+)['\"]", clean):
            for name in m.group(1).split(","):
                name = name.strip().split(" as ")[-1].strip()
                if name:
                    imports[name] = m.group(2)
        for start, end, obj in _objects(clean):
            pm = re.search(r"\bpath\s*:\s*['\"`]([^'\"`]*)['\"`]", obj)
            if not pm:
                continue
            path = pm.group(1)
            inner = obj[pm.end():]
            if re.search(r"\bpath\s*:", inner) and "children" not in obj[:obj.find("path", pm.end()) if "path" in inner else 0]:
                pass
            comp = re.search(r"\bcomponent\s*:\s*(\w+)", obj)
            lazy = re.search(r"loadComponent\s*:\s*\(\)\s*=>\s*import\(\s*['\"]([^'\"]+)['\"]\s*\)(?:\s*\.then\(\s*\w+\s*=>\s*\w+\.(\w+))?", obj)
            children = re.search(r"loadChildren\s*:\s*\(\)\s*=>\s*import\(\s*['\"]([^'\"]+)['\"]", obj)
            redirect = re.search(r"redirectTo\s*:", obj)
            title = re.search(r"\btitle\s*:\s*['\"`]([^'\"`]+)['\"`]", obj)
            desc = re.search(r"description\s*:\s*['\"`]([^'\"`]+)['\"`]", obj)
            cls, cfile = None, None
            if comp:
                cls = comp.group(1)
                cfile = _resolve(files, rf, imports.get(cls), cls)
            elif lazy:
                cls = lazy.group(2)
                cfile = _resolve(files, rf, lazy.group(1), cls)
            key = (rf, start)
            if key in seen:
                continue
            seen.add(key)
            routes.append({"path": path, "file": rf, "component": cls, "component_file": cfile,
                           "title": title.group(1) if title else "", "description": desc.group(1) if desc else "",
                           "redirect": bool(redirect), "lazy_children": children.group(1) if children else "",
                           "wildcard": path == "**", "param": ":" in path, "obj": obj})
    return routes


def _resolve(files, from_file, spec, cls):
    """Find the .ts file for an import spec or a class name."""
    if spec and spec.startswith("."):
        base = os.path.normpath(os.path.join(os.path.dirname(from_file), spec)).replace("\\", "/")
        for cand in (base + ".ts", base + "/index.ts", base + ".component.ts"):
            if cand in files:
                return cand
    if cls:
        for p, src in files.items():
            if p.endswith(".ts") and re.search(rf"export\s+(default\s+)?class\s+{cls}\b", src):
                return p
    return None


def component_template(files, ts_path):
    """(template_path, template_html) for a component .ts file."""
    if not ts_path or ts_path not in files:
        return None, ""
    src = files[ts_path]
    m = re.search(r"templateUrl\s*:\s*['\"]([^'\"]+)['\"]", src)
    if m:
        p = os.path.normpath(os.path.join(os.path.dirname(ts_path), m.group(1))).replace("\\", "/")
        return p, files.get(p, "")
    m = re.search(r"template\s*:\s*`(.*?)`", src, re.S)
    if m:
        return ts_path, m.group(1)
    guess = ts_path[:-3] + ".html"
    return (guess, files[guess]) if guess in files else (None, "")


def _full_path(r, parents):
    return "/" + "/".join(x.strip("/") for x in parents + [r["path"]] if x.strip("/"))


# ═══════════════════════════════════════ checks ═══════════════════════════════════════
def _add(out, sev, cat, file, issue, evidence, fix, line=None):
    out.append({"Severity": sev, "Category": cat, "File": file, "Line": str(line or ""), "Issue": issue,
                "Evidence": evidence[:200], "Fix": fix})


def _line_of(text, idx):
    return text.count("\n", 0, idx) + 1


def template_checks(out, path, html):
    if not html:
        return
    h1 = [m for m in re.finditer(r"<h1[\s>]", html, re.I)]
    if len(h1) > 1:
        _add(out, "Medium", "On-page", path, "More than one <h1> in this template", f"{len(h1)} × <h1>",
             "Keep one <h1> per page; change the others to <h2>.", _line_of(html, h1[1].start()))
    for m in re.finditer(r"<img\b(?![^>]*\balt\s*=)(?![^>]*\[alt\])(?![^>]*\[attr\.alt\])[^>]*>", html, re.I):
        _add(out, "Medium", "Accessibility", path, "Image without alt", m.group(0)[:120],
             'Add a short description: alt="…" (alt="" only for decoration).', _line_of(html, m.start()))
    for m in re.finditer(r"<(div|span|li|button|p|section|img|mat-card|td|tr)\b[^>]*\brouterLink\b[^>]*>", html, re.I):
        _add(out, "High", "Links", path, "Link Google cannot follow (routerLink on a non-link element)", m.group(0)[:140],
             f"Use <a routerLink=…> instead of <{m.group(1)} routerLink> so a real href is rendered.", _line_of(html, m.start()))
    for m in re.finditer(r"<(?!a\b)(\w[\w-]*)\b[^>]*\(click\)\s*=\s*['\"][^'\"]*(navigate|navigateByUrl|location\.href|window\.open)[^'\"]*['\"][^>]*>", html, re.I):
        _add(out, "High", "Links", path, "Navigation by click handler (no link for Google)", m.group(0)[:140],
             "Replace with <a routerLink=\"/page\">…</a>.", _line_of(html, m.start()))
    for m in re.finditer(r"<a\b[^>]*href\s*=\s*['\"](#|javascript:[^'\"]*)['\"][^>]*>", html, re.I):
        if "routerLink" not in m.group(0):
            _add(out, "Medium", "Links", path, "Dead link (href=\"#\" or javascript:)", m.group(0)[:120],
                 "Point the link to a real URL with routerLink or href.", _line_of(html, m.start()))
    for m in re.finditer(r"<a\b[^>]*target\s*=\s*['\"]_blank['\"][^>]*>", html, re.I):
        if "noopener" not in m.group(0):
            _add(out, "Low", "Security", path, "target=_blank without rel=noopener", m.group(0)[:120],
                 'Add rel="noopener".', _line_of(html, m.start()))
    for m in re.finditer(r">\s*(click here|read more|learn more|here|more)\s*</a>", html, re.I):
        _add(out, "Low", "Links", path, "Generic link text", m.group(0)[:80],
             "Use descriptive link text, e.g. \"11+ mock exam dates\".", _line_of(html, m.start()))
    levels = [int(x) for x in re.findall(r"<h([1-6])[\s>]", html, re.I)]
    for a, b in zip(levels, levels[1:]):
        if b > a + 1:
            _add(out, "Low", "On-page", path, "Heading level skipped", f"h{a} → h{b}", "Use headings in order (h2 after h1, h3 after h2).")
            break
    plain_imgs = len(re.findall(r"<img\b(?![^>]*ngSrc)[^>]*\bsrc\s*=", html, re.I))
    if plain_imgs >= 2:
        _add(out, "Low", "Speed", path, "Images not using NgOptimizedImage", f"{plain_imgs} <img src> without ngSrc",
             "Use NgOptimizedImage (ngSrc + width/height, priority on the hero image) for lazy loading and no layout shift.")


def analyse(files, images, site):
    out = []
    pkg = {}
    try:
        pkg = json.loads(files.get("package.json", "{}"))
    except Exception:
        pass
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    ng_ver = re.sub(r"[^\d.]", "", deps.get("@angular/core", "")) or "unknown"
    ssr = any(k in deps for k in ("@angular/ssr", "@nguniversal/express-engine", "@angular/platform-server"))
    ang = {}
    try:
        ang = json.loads(re.sub(r"(?m)^\s*//.*$", "", files.get("angular.json", "{}")))
    except Exception:
        pass
    proj = next(iter(ang.get("projects", {}).values()), {})
    build = (proj.get("architect") or proj.get("targets") or {}).get("build", {})
    opts = build.get("options", {})
    assets = json.dumps(opts.get("assets", []))
    prerender = bool(opts.get("prerender") or opts.get("outputMode") or "prerender" in json.dumps(build))
    src_root = proj.get("sourceRoot", "src")
    if not ssr:
        _add(out, "Critical", "Rendering", "package.json", "No server-side rendering / prerendering",
             f"Angular {ng_ver} with no @angular/ssr: Google first sees an empty page",
             "Run `ng add @angular/ssr` and prerender the public routes (the fix pack includes routes.txt).")
    elif not prerender:
        _add(out, "Medium", "Rendering", "angular.json", "SSR installed but routes are not prerendered", "no prerender option",
             "Enable prerender for the public routes (faster first load, cheaper hosting).")
    has_robots = any(p.endswith("robots.txt") for p in files)
    has_sitemap = any(p.endswith("sitemap.xml") for p in files)
    if not has_robots or "robots.txt" not in assets:
        _add(out, "High", "Indexing", f"{src_root}/robots.txt", "robots.txt missing or not published",
             "file missing" if not has_robots else "not listed in angular.json assets", "Fix pack adds the file and the assets entry.")
    if not has_sitemap or "sitemap.xml" not in assets:
        _add(out, "High", "Indexing", f"{src_root}/sitemap.xml", "sitemap.xml missing or not published",
             "file missing" if not has_sitemap else "not listed in angular.json assets", "Fix pack generates it from your routes.")
    idx_path = next((p for p in (f"{src_root}/index.html", "src/index.html") if p in files), None)
    idx = files.get(idx_path or "", "")
    if idx:
        if not re.search(r"<html[^>]*\blang=", idx):
            _add(out, "Medium", "On-page", idx_path, "No lang attribute on <html>", "<html>", 'Use <html lang="en-GB">.')
        if 'name="viewport"' not in idx:
            _add(out, "High", "Mobile", idx_path, "No viewport meta tag", "", "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">.")
        if re.search(r'rel=["\']canonical["\']', idx):
            _add(out, "High", "Indexing", idx_path, "One fixed canonical for the whole site",
                 "canonical set in index.html, so every page claims to be the same URL",
                 "Remove it from index.html; SeoService sets a canonical per page.")
        if not re.search(r'name=["\']description["\']', idx):
            _add(out, "Low", "On-page", idx_path, "No default meta description in index.html", "",
                 "Add a default description (SeoService replaces it per page).")
    all_ts = "\n".join(v for k, v in files.items() if k.endswith(".ts"))
    has_meta_service = bool(re.search(r"\b(Meta|Title)\b.*@angular/platform-browser", all_ts)) or "updateTag(" in all_ts
    has_title_strategy = "TitleStrategy" in all_ts
    has_jsonld = "application/ld+json" in "\n".join(files.values())

    routes = parse_routes(files)
    public = [r for r in routes if not (r["redirect"] or r["wildcard"] or r["param"] or r["lazy_children"]) and
              not re.search(r"(login|signin|signup|register|admin|dashboard|account|profile|auth|reset|verify|checkout|cart|payment)",
                            r["path"], re.I)]
    route_rows = []
    for r in public:
        tpath, html = component_template(files, r["component_file"])
        ts = files.get(r["component_file"] or "", "")
        sets_title = bool(r["title"]) or "setTitle(" in ts or re.search(r"seo\w*\.\w+\(", ts, re.I) is not None
        sets_desc = bool(r["description"]) or re.search(r"name\s*:\s*['\"]description", ts) is not None or \
            re.search(r"seo\w*\.\w+\(", ts, re.I) is not None
        h1 = len(re.findall(r"<h1[\s>]", html, re.I))
        words = len(re.sub(r"<[^>]+>|\{\{.*?\}\}", " ", html).split())
        route_rows.append({"Route": "/" + r["path"].strip("/"), "Component": r["component"] or "–",
                           "Component file": r["component_file"] or "not found", "Template": tpath or "–",
                           "Title set": "yes" if sets_title else "no", "Description set": "yes" if sets_desc else "no",
                           "H1 in template": h1, "Template words": words})
        file_for = r["component_file"] or r["file"]
        if not sets_title:
            _add(out, "High", "On-page", r["file"], "Route has no page title", f"path: '{r['path']}'",
                 "Fix pack adds title: '…' to this route (Angular sets <title> automatically).")
        if not sets_desc:
            _add(out, "High", "On-page", file_for, "Page sets no meta description", f"/{r['path']}",
                 "Fix pack adds data: { description } to the route; SeoService applies it.")
        if html and h1 == 0:
            _add(out, "Medium", "On-page", tpath, "Page template has no <h1>", f"/{r['path']}",
                 "Add one <h1> with the page's main keyword (unless the layout component provides it).")
        template_checks(out, tpath, html)
    # shared layout templates (header, footer, nav) that affect every page
    for p, html in files.items():
        if p.endswith(".html") and re.search(r"(header|footer|nav|menu|layout|sidebar)", p, re.I) and p != idx_path:
            template_checks(out, p, html)
    if public and not has_meta_service and not has_title_strategy:
        _add(out, "High", "On-page", "src/app", "No title/meta handling anywhere in the app",
             "Title and Meta services are never used", "Fix pack adds SeoService (title, description, canonical, Open Graph per route).")
    if not has_jsonld:
        _add(out, "Medium", "Schema", "src/app", "No structured data (JSON-LD) in the code",
             "no application/ld+json", "Add EducationalOrganization on the homepage and Course/FAQPage on course pages.")
    for p, size in images.items():
        kb = size / 1024
        if kb > 300:
            _add(out, "Medium", "Speed", p, "Large image in the project", f"{kb:.0f} KB", "Compress and convert to WebP/AVIF (aim < 150 KB).")
        elif kb > 100 and not p.lower().endswith((".webp", ".avif", ".svg")):
            _add(out, "Low", "Speed", p, "Image not in a modern format", f"{kb:.0f} KB", "Convert to WebP or AVIF.")
    budgets = json.dumps(build.get("configurations", {}).get("production", {}).get("budgets", []))
    if '"maximumError": "' in budgets:
        m = re.search(r'"type":\s*"initial".*?"maximumError":\s*"(\d+)(mb|kb)', budgets, re.I | re.S)
        if m and (m.group(2).lower() == "mb" and int(m.group(1)) >= 3):
            _add(out, "Low", "Speed", "angular.json", "Very large initial bundle budget", m.group(0)[-30:],
                 "Lazy-load routes so the first page downloads less JavaScript.")
    out.sort(key=lambda i: (SEV_ORDER[i["Severity"]], i["File"]))
    info = {"angular": ng_ver, "ssr": ssr, "prerender": prerender, "routes": len(routes), "public_routes": len(public),
            "files": len(files), "images": len(images), "src_root": src_root, "index": idx_path,
            "has_robots": has_robots, "has_sitemap": has_sitemap}
    return {"issues": out, "routes": routes, "public": public, "route_rows": route_rows, "info": info, "site": site}


def code_score(res):
    w = {"Critical": 22, "High": 7, "Medium": 2.5, "Low": 0.6}
    types = {}
    for i in res["issues"]:
        types.setdefault((i["Severity"], i["Issue"]), 0)
        types[(i["Severity"], i["Issue"])] += 1
    import math
    d = sum(w[s] * min(2.0, 1 + math.log10(n)) for (s, _), n in types.items())
    return int(round(100 * math.exp(-d / 80)))


# ═══════════════════════════════════════ fix pack ═══════════════════════════════════════
SEO_SERVICE = """import { Injectable, inject } from '@angular/core';
import { DOCUMENT } from '@angular/common';
import { Meta } from '@angular/platform-browser';
import { ActivatedRoute, NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs/operators';

/**
 * Sets the meta description, canonical URL and Open Graph tags for every page from the route's data,
 * e.g. { path: 'gcse-tuition', title: 'GCSE Tuition | Sehyog Academy', data: { description: '…' } }.
 * The page <title> comes from the route's `title` (built into Angular).
 */
@Injectable({ providedIn: 'root' })
export class SeoService {
  private readonly base = '__SITE__';
  private router = inject(Router);
  private route = inject(ActivatedRoute);
  private meta = inject(Meta);
  private doc = inject(DOCUMENT);

  init() {
    this.router.events.pipe(filter(e => e instanceof NavigationEnd)).subscribe(() => {
      let r = this.route;
      while (r.firstChild) { r = r.firstChild; }
      const data = r.snapshot.data || {};
      const url = this.base + this.router.url.split(/[?#]/)[0].replace(/\\/$/, '');
      const title = this.doc.title;
      const description = data['description'] || '';
      if (description) { this.meta.updateTag({ name: 'description', content: description }); }
      this.meta.updateTag({ property: 'og:title', content: title });
      this.meta.updateTag({ property: 'og:description', content: description });
      this.meta.updateTag({ property: 'og:url', content: url || this.base + '/' });
      this.meta.updateTag({ property: 'og:type', content: 'website' });
      this.meta.updateTag({ property: 'og:image', content: data['image'] || this.base + '/assets/og-image.jpg' });
      this.meta.updateTag({ name: 'twitter:card', content: 'summary_large_image' });
      let link = this.doc.querySelector<HTMLLinkElement>('link[rel="canonical"]');
      if (!link) { link = this.doc.createElement('link'); link.rel = 'canonical'; this.doc.head.appendChild(link); }
      link.href = url || this.base + '/';
    });
  }

  /** Add or replace one JSON-LD block, e.g. schema('course', {...}). */
  schema(id: string, data: object) {
    let s = this.doc.getElementById('ld-' + id) as HTMLScriptElement | null;
    if (!s) { s = this.doc.createElement('script'); s.type = 'application/ld+json'; s.id = 'ld-' + id; this.doc.head.appendChild(s); }
    s.text = JSON.stringify(data);
  }
}
"""


def _nice(path):
    words = path.strip("/").split("/")[-1].replace("-", " ").replace("_", " ").strip()
    words = re.sub(r"\b(\d+) plus\b", r"\1+", words, flags=re.I)
    return " ".join(w.upper() if w.lower() in ("gcse", "ks2", "ks3", "sats", "uk") else w.capitalize() for w in words.split()) or "Home"


def meta_for_routes(res, kit, live=None):
    """Title (≤60) and description (140–158) for every public route: AI when available, sensible defaults otherwise."""
    brand = getattr(kit.cfg, "BRAND", "Sehyog Academy")
    routes = [("/" + r["path"].strip("/")) for r in res["public"]]
    ctx = {}
    if live:
        for p in live.get("pages", []):
            d = p.get("dom") or {}
            ctx[urlparse(p["url"]).path.rstrip("/") or "/"] = (d.get("title", ""), d.get("text_head", "")[:200])
    meta = {r: {"title": f"{_nice(r)} | {brand}"[:60] if r != "/" else f"{brand} | Online Tuition UK"[:60],
                "description": ""} for r in routes}
    try:
        lines = "\n".join(f"- {r}: current title '{ctx.get(r, ('', ''))[0]}', text: {ctx.get(r, ('', ''))[1]}" for r in routes)
        data = kit.ai.ask_json(
            f"Website: {res['site']} ({brand}, UK online tuition: 11+, KS2, KS3, GCSE, A-Level, mock exams).\n"
            f"Write SEO metadata for each route:\n{lines}\n\n"
            'Return JSON {"/route": {"title": "...", "description": "..."}}. Title 45–60 characters, main keyword first, '
            f"ending with ' | {brand}' when it fits. Description 140–158 characters: who it is for, the benefit, a call to "
            "action. UK spelling. No invented prices, results or claims.", temperature=0.4, lite=True)
        if isinstance(data, dict):
            for r, v in data.items():
                r = "/" + str(r).strip("/")
                if r in meta and isinstance(v, dict):
                    if 25 <= len(v.get("title", "")) <= 65:
                        meta[r]["title"] = v["title"].strip()
                    if 100 <= len(v.get("description", "")) <= 170:
                        meta[r]["description"] = v["description"].strip()
    except Exception:
        pass
    for r, m in meta.items():
        if not m["description"]:
            topic = _nice(r) if r != "/" else "11+, GCSE and A-Level"
            m["description"] = (f"{topic} with {brand}: expert UK tutors, small online classes and mock exams. "
                                "Book a free consultation today.")[:158]
    return meta


def _ts_str(s):
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def build_fix_pack(files, res, meta, site):
    """Return (changes: {path: (old, new)}, notes: [str])."""
    changes, notes = {}, []
    src = res["info"]["src_root"]

    def put(path, new):
        old = changes.get(path, (files.get(path, ""), None))[0]
        if new != old:
            changes[path] = (old, new)

    # 1. SeoService
    svc = f"{src}/app/core/seo.service.ts"
    if svc not in files:
        put(svc, SEO_SERVICE.replace("__SITE__", site))
        notes.append(f"Added {svc}: description, canonical and Open Graph for every page from route data.")
    # 2. start the service in the root component
    app_ts = next((p for p in (f"{src}/app/app.component.ts", f"{src}/app/app.ts") if p in files), None)
    if app_ts and "SeoService" not in files[app_ts]:
        t = files[app_ts]
        rel = "./core/seo.service"
        t2 = f"import {{ SeoService }} from '{rel}';\n" + t
        if re.search(r"import\s*\{[^}]*\binject\b[^}]*\}\s*from\s*['\"]@angular/core['\"]", t2) is None:
            t2 = re.sub(r"import\s*\{([^}]*)\}\s*from\s*(['\"])@angular/core\2",
                        lambda m: f"import {{{m.group(1).rstrip()}, inject }} from {m.group(2)}@angular/core{m.group(2)}", t2, count=1)
            if "inject" not in t2.split("@angular/core")[0]:
                t2 = "import { inject } from '@angular/core';\n" + t2
        t2, n = re.subn(r"(export\s+class\s+\w+[^{]*\{)", r"\1\n  private readonly seo = inject(SeoService);\n  private readonly seoInit = this.seo.init();\n", t2, count=1)
        if n:
            put(app_ts, t2)
            notes.append(f"{app_ts}: SeoService started once for the whole app.")
    elif not app_ts:
        notes.append("Root component not found: call inject(SeoService).init() once in your root component.")
    # 3. titles + descriptions on routes
    by_file = {}
    for r in res["public"]:
        by_file.setdefault(r["file"], []).append(r)
    for rf, rs in by_file.items():
        text = changes.get(rf, (files[rf], files[rf]))[1] or files[rf]
        added = 0
        for r in rs:
            key = "/" + r["path"].strip("/")
            m = meta.get(key)
            if not m:
                continue
            pat = re.compile(r"(\bpath\s*:\s*(['\"`])" + re.escape(r["path"]) + r"\2\s*,?)")
            hit = None
            for mm in pat.finditer(text):
                obj_start = text.rfind("{", 0, mm.start())
                obj_end = text.find("}", mm.end())
                body = text[obj_start:obj_end]
                if re.search(r"\b(component|loadComponent)\s*:", text[obj_start:text.find("}", mm.end()) + 400]):
                    hit = (mm, body)
                    break
            if not hit:
                continue
            mm, body = hit
            ins = ""
            if not r["title"]:
                ins += f" title: {_ts_str(m['title'])},"
            if not r["description"] and "data:" not in body:
                ins += f" data: {{ description: {_ts_str(m['description'])} }},"
            if ins:
                seg = mm.group(1)
                text = text[:mm.start()] + (seg if seg.rstrip().endswith(",") else seg + ",") + ins + text[mm.end():]
                added += 1
        if added:
            put(rf, text)
            notes.append(f"{rf}: added title and meta description to {added} route(s).")
    # 4. robots.txt + sitemap.xml + angular.json assets
    paths = sorted({"/" + r["path"].strip("/") for r in res["public"]})
    rob = f"{src}/robots.txt"
    if rob not in files:
        put(rob, f"User-agent: *\nAllow: /\n\nSitemap: {site}/sitemap.xml\n")
        notes.append(f"Added {rob}.")
    sm = f"{src}/sitemap.xml"
    body = "\n".join(f"  <url><loc>{site}{'' if p == '/' else p}</loc></url>" for p in paths)
    put(sm, f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{body}\n</urlset>\n')
    notes.append(f"{sm}: {len(paths)} public pages from your routes.")
    if "angular.json" in files:
        aj = files["angular.json"]
        for f in ("robots.txt", "sitemap.xml"):
            if f"{src}/{f}" not in aj:
                aj2 = re.sub(r'("assets"\s*:\s*\[)', rf'\1\n              "{src}/{f}",', aj, count=1)
                if aj2 != aj:
                    aj = aj2
        put("angular.json", aj)
        if aj != files["angular.json"]:
            notes.append("angular.json: robots.txt and sitemap.xml added to assets so they are published.")
    # 5. index.html
    ip = res["info"]["index"]
    if ip:
        h = files[ip]
        h2 = re.sub(r"<html(?![^>]*\blang=)", '<html lang="en-GB"', h, count=1)
        h2 = re.sub(r'\s*<link[^>]*rel=["\']canonical["\'][^>]*>', "", h2)
        if 'name="viewport"' not in h2:
            h2 = h2.replace("<head>", '<head>\n  <meta name="viewport" content="width=device-width, initial-scale=1">', 1)
        if h2 != h:
            put(ip, h2)
            notes.append(f"{ip}: lang=\"en-GB\", viewport, and the site-wide canonical removed (set per page now).")
    # 6. prerender list
    put("routes.txt", "\n".join(paths) + "\n")
    if not res["info"]["ssr"]:
        notes.append("routes.txt: the public routes to prerender after `ng add @angular/ssr`.")
    return changes, notes


def pack_zip(changes, notes):
    buf = io.BytesIO()
    patch = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, (old, new) in sorted(changes.items()):
            z.writestr(path, new)
            patch += difflib.unified_diff(old.splitlines(True) if old else [], new.splitlines(True),
                                          fromfile=f"a/{path}" if old else "/dev/null", tofile=f"b/{path}")
        z.writestr("SEO-CHANGES.md", "# Sehyog SEO fix pack\n\n" + "\n".join(f"- {n}" for n in notes) +
                   "\n\nApply: copy these files into the project (same paths), or run `git apply sehyog-seo.patch`.\n"
                   "Then: `ng build` and check a few pages before deploying.\n")
        z.writestr("sehyog-seo.patch", "".join(patch))
    return buf.getvalue(), "".join(patch)


# ═══════════════════════════════════════ UI ═══════════════════════════════════════
GUIDE = """**Connect the repository once (read-only, no admin needed)**

1. On GitHub (logged in as you): **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**
2. Repository access: **Only select repositories** → choose the website repo
3. Permissions → Repository permissions → **Contents: Read-only** (nothing else)
4. Copy the token, then in Streamlit **Manage app → Settings → Secrets** add:
```
GITHUB_TOKEN = "github_pat_..."
GITHUB_REPO = "owner/repo-name"
GITHUB_BRANCH = "main"
```
The token can only read that one repository; it cannot change code. If the company organisation must approve tokens,
upload a ZIP instead (GitHub → Code → Download ZIP)."""


def render(kit, live=None):
    th = kit.th
    S = st.session_state
    site = getattr(kit.cfg, "SITE_URL", "https://www.sehyog.co.uk").rstrip("/")
    token, repo, branch = _secret("GITHUB_TOKEN"), _secret("GITHUB_REPO"), _secret("GITHUB_BRANCH")
    left, right = st.columns([4, 7], gap="large")
    with left:
        st.markdown('<div class="sx-label" style="margin:2px 0 8px">Source code</div>', unsafe_allow_html=True)
        if token and repo:
            st.markdown(th.card(f'<div class="sx-check"><span>Repository</span><span class="d">{th.esc(repo)}'
                                f'{" · " + th.esc(branch) if branch else ""}</span></div>', "Connected (read-only)"),
                        unsafe_allow_html=True)
            go = st.button("Analyse code from GitHub", type="primary", width="stretch", key="p2c_go")
        else:
            go = False
            with st.expander("Connect GitHub (recommended)", expanded=False):
                st.markdown(GUIDE)
        up = st.file_uploader("…or upload the project ZIP", type="zip", key="p2c_zip")
        go_zip = st.button("Analyse uploaded ZIP", width="stretch", key="p2c_go_zip", disabled=up is None)
        st.caption("Only code files are read (node_modules and build output are skipped). Nothing is changed on GitHub.")
    with right:
        if go or go_zip:
            with st.spinner("Reading the project and checking every route…"):
                try:
                    files, images = load_from_github(repo, token, branch) if go else _from_zip_bytes(up.getvalue())
                    if not any(p.endswith("angular.json") or p.endswith("package.json") for p in files):
                        st.error("This doesn't look like an Angular project (no angular.json or package.json found).")
                        return
                    S.p2c_files, S.p2c_images = files, images
                    S.p2c = analyse(files, images, site)
                    S.pop("p2c_pack", None)
                except Exception as e:
                    st.error(f"Could not read the project: {e}")
                    return
        res = S.get("p2c")
        if not res:
            st.markdown(th.card(
                '<div style="color:#AFC0E0;line-height:1.7">Connect the website\'s GitHub repository (or upload its ZIP) to '
                "check the code behind every page: routes without titles or descriptions, links Google can't follow, "
                "missing alt text, SSR, robots/sitemap, structured data and heavy images. You then get a <b>fix pack</b>: "
                "the changed files and a .patch, ready for a developer to review and apply.</div>", "Code audit"),
                unsafe_allow_html=True)
            return
        info = res["info"]
        score = code_score(res)
        iss = pd.DataFrame(res["issues"])
        types = iss.drop_duplicates("Issue") if not iss.empty else iss
        st.markdown(th.kpis([(f"{score}/100", "Code SEO health", "ok" if score >= 80 else "warn"),
                             (f"{info['public_routes']}/{info['routes']}", "Public routes / all", ""),
                             (int((types["Severity"].isin(["Critical", "High"])).sum()) if not types.empty else 0, "Error types", "warn"),
                             ("yes" if info["ssr"] else "no", f"SSR · Angular {info['angular']}", "ok" if info["ssr"] else "warn")]),
                    unsafe_allow_html=True)
        t1, t2, t3, t4 = st.tabs(["Issues", "Routes", "Fix pack", "Files"])
        with t1:
            if iss.empty:
                st.success("No code issues found.")
            else:
                g = iss.groupby(["Severity", "Issue"]).agg(Files=("File", "nunique"), Count=("File", "size"),
                                                           Example=("Evidence", "first"), Fix=("Fix", "first")).reset_index()
                g["o"] = g["Severity"].map(SEV_ORDER)
                st.markdown("**Issue types**")
                st.dataframe(g.sort_values(["o", "Count"], ascending=[True, False]).drop(columns="o"), hide_index=True, width="stretch")
                st.markdown("**Every finding with file and line**")
                st.dataframe(iss[["Severity", "File", "Line", "Issue", "Evidence", "Fix"]], hide_index=True, width="stretch", height=420)
        with t2:
            st.caption("Every public route, the component that renders it, and whether it sets a title and description.")
            st.dataframe(pd.DataFrame(res["route_rows"]), hide_index=True, width="stretch", height=460)
        with t3:
            st.markdown("Builds the changed files for the problems that can be fixed safely and automatically: "
                        "titles and meta descriptions on every route, SeoService (canonical + Open Graph per page), "
                        "robots.txt, sitemap.xml, angular.json assets, index.html basics and the prerender list.")
            if st.button("Build fix pack", type="primary", key="p2c_build"):
                with st.spinner("Writing titles and descriptions for every route…"):
                    meta = meta_for_routes(res, kit, live)
                    changes, notes = build_fix_pack(S.p2c_files, res, meta, site)
                    S.p2c_pack = (pack_zip(changes, notes), changes, notes, meta)
            pack = S.get("p2c_pack")
            if pack:
                (zbytes, patch), changes, notes, meta = pack
                st.success(f"{len(changes)} file(s) changed or added.")
                c1, c2 = st.columns(2)
                c1.download_button("Download fix pack (ZIP)", zbytes, "sehyog-seo-fix-pack.zip", "application/zip",
                                   width="stretch", type="primary")
                c2.download_button("Download .patch (git apply)", patch, "sehyog-seo.patch", "text/x-diff", width="stretch")
                st.markdown("\n".join(f"- {n}" for n in notes))
                st.markdown("**Titles and descriptions written for each route**")
                st.dataframe(pd.DataFrame([{"Route": r, "Title": m["title"], "Title len": len(m["title"]),
                                            "Description": m["description"], "Desc len": len(m["description"])}
                                           for r, m in meta.items()]), hide_index=True, width="stretch")
                pick = st.selectbox("Preview a change", sorted(changes), key="p2c_prev")
                old, new = changes[pick]
                diff = "".join(difflib.unified_diff(old.splitlines(True) if old else [], new.splitlines(True),
                                                    f"a/{pick}", f"b/{pick}"))
                st.code(diff or new, language="diff")
                st.caption("Review the changes, run `ng build`, and check a few pages before deploying. "
                           "Template fixes (links on div/button, alt text, extra H1) are listed under Issues with file and line.")
        with t4:
            st.caption(f"{info['files']} code files and {info['images']} images read.")
            st.dataframe(pd.DataFrame([{"File": p, "Lines": S.p2c_files[p].count("\n") + 1} for p in sorted(S.p2c_files)]),
                         hide_index=True, width="stretch", height=420)

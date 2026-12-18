"""SEO scoring, article prompt, quality gate and schema for Sehyog content."""
import re
import json
import datetime as dt

import sehyog_config as cfg
import sehyog_ai as ai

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


def rank_meta(strategy):
    kw = strategy["primary_keyword"]
    titles = sorted(({"text": t.strip(), **dict(zip(("score", "notes"), score_title(t.strip(), kw)))}
                     for t in strategy["title_candidates"] if isinstance(t, str) and t.strip()),
                    key=lambda r: -r["score"])
    descs = sorted(({"text": d.strip(), **dict(zip(("score", "notes"), score_description(d.strip(), kw)))}
                    for d in strategy["description_candidates"] if isinstance(d, str) and d.strip()),
                   key=lambda r: -r["score"])
    return titles, descs


# ───────────────────────── article prompt ─────────────────────────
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
        data = ai.ask_json(prompt, system=ai.humanizer_system(tone), temperature=0.8)
        new = data.get("rewrites", [])
    except ai.LLMError:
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

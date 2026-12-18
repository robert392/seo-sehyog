"""Markdown article → clean, document-style PDF (ReportLab). Plain layout that reads like a normal document."""
import io
import os
import re
import datetime as dt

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

import sehyog_config as cfg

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

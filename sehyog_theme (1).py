"""Professional animated theme for the Sehyog AI dashboard. Pure CSS + inline SVG (no emojis, no JS)."""
import html as _h
import datetime as _dt

import streamlit as st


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
          ("draft", "Draft", "Expert article"), ("humanize", "Humanize", "Natural voice"),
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

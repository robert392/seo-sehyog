"""Gemini engine (free tier) for Sehyog: rate-limited calls, streaming, search grounding, JSON mode, humanizer."""
import re
import json
import time
import statistics

import sehyog_config as cfg

_client = None
_types = None
_last_call = [0.0]


class LLMError(Exception):
    """Clean, user-facing engine error."""


def engine_status():
    """(ready, reason) for the header and a precise message when the engine is offline."""
    if not (cfg.gemini_key() or "").strip():
        return False, "AI engine not connected: GEMINI_API_KEY was not found in this app's Secrets."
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
        _client = genai.Client(api_key=key)
        _client._sehyog_key = key
        _types = types
        return _client
    except Exception as e:
        raise LLMError(f"AI engine could not start: {e}")


def _wait_turn():
    gap = cfg.GEMINI_MIN_INTERVAL - (time.time() - _last_call[0])
    if gap > 0:
        time.sleep(gap)


def _friendly(e):
    m = str(e)
    if "API key not valid" in m or "API_KEY_INVALID" in m:
        return "The AI engine credentials were rejected. Check the app configuration."
    if "429" in m or "RESOURCE_EXHAUSTED" in m:
        return "The AI engine is at its free-tier limit. Please try again in a minute."
    if "NOT_FOUND" in m or "404" in m:
        return f"The configured AI model ({cfg.GEMINI_MODEL}) is not available."
    return f"AI engine error: {m[:180]}"


def _config(system=None, temperature=0.7, grounded=False, json_mode=False):
    kw = {"temperature": temperature}
    if system:
        kw["system_instruction"] = system
    if grounded:
        kw["tools"] = [_types.Tool(google_search=_types.GoogleSearch())]
    if json_mode:
        kw["response_mime_type"] = "application/json"
    return _types.GenerateContentConfig(**kw)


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


def ask(prompt, system=None, temperature=0.7, grounded=False, json_mode=False, retries=3, api_key=None):
    """One call with retries. Returns (text, sources). Raises LLMError."""
    client = get_client(api_key)
    if client is None:
        raise LLMError("AI engine is not configured.")
    last = None
    for attempt in range(1, retries + 1):
        _wait_turn()
        try:
            resp = client.models.generate_content(model=cfg.GEMINI_MODEL, contents=prompt,
                                                  config=_config(system, temperature, grounded, json_mode))
            _last_call[0] = time.time()
            text = (getattr(resp, "text", None) or "").strip()
            if text:
                return text, (_sources(resp) if grounded else [])
            last = LLMError("The AI engine returned an empty response.")
        except Exception as e:
            _last_call[0] = time.time()
            msg = str(e)
            if grounded and "429" not in msg and ("search" in msg.lower() or "tool" in msg.lower()):
                grounded = False          # search grounding unavailable on this key → continue ungrounded
                continue
            last = LLMError(_friendly(e))
            if "credentials" in str(last) or "not available" in str(last):
                break
            time.sleep(20 * attempt if "limit" in str(last) else 3 * attempt)
    raise last


def ask_json(prompt, system=None, temperature=0.5, api_key=None):
    text, _ = ask(prompt, system, temperature, json_mode=True, api_key=api_key)
    data = parse_json(text)
    if data is None:
        raise LLMError("The AI engine returned an unreadable plan.")
    return data


def stream(prompt, system=None, temperature=0.7, api_key=None):
    """Yield text chunks live. Falls back to one full call if streaming fails before any text."""
    client = get_client(api_key)
    if client is None:
        raise LLMError("AI engine is not configured.")
    _wait_turn()
    got_any = False
    try:
        for chunk in client.models.generate_content_stream(model=cfg.GEMINI_MODEL, contents=prompt,
                                                           config=_config(system, temperature)):
            t = getattr(chunk, "text", None)
            if t:
                got_any = True
                yield t
        _last_call[0] = time.time()
        if got_any:
            return
    except Exception as e:
        _last_call[0] = time.time()
        if got_any:
            raise LLMError(_friendly(e))
    yield ask(prompt, system, temperature, api_key=api_key)[0]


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

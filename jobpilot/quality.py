"""Deterministic quality checks for a tailored packet. No Claude calls; findings are non-blocking warnings.

Based on how screening is changing (Dice, "6 Resume Screening Shifts That Will Raise the Bar in 2027"):
  - simple, classic formats: newer parsers miss or scramble tables, columns, text boxes and graphics
  - visual hierarchy: recruiters scan in an F-pattern for ~6-7 seconds, so the top third has to carry the
    job's most important requirements
  - authenticity screening: every listed skill should be demonstrable, so skills that no bullet backs up
    are flagged
  - AI-content detection: stock LLM phrasing reads as unedited AI output
"""
from __future__ import annotations

import re

STANDARD_SECTIONS = {
    "summary": re.compile(r"summary|profile|about", re.I),
    "experience": re.compile(r"experience|employment|work history", re.I),
    "skills": re.compile(r"skills|competenc|expertise|technolog", re.I),
    "education": re.compile(r"education", re.I),
}

AI_PHRASES = [
    "passionate", "results-driven", "synergy", "synergies", "delve", "tapestry", "testament to",
    "in today's fast-paced", "fast-paced environment", "ever-evolving", "ever-changing landscape",
    "cutting-edge", "game-changer", "game changer", "seamless", "seamlessly", "unlock", "elevate",
    "harness the power", "navigate the complexities", "at the intersection of", "proven track record",
    "dedicated professional", "detail-oriented", "team player", "hit the ground running", "dynamic",
    "thrilled", "i am writing to express", "i am excited to apply", "excited to bring", "spearheaded",
    "orchestrated", "transformative", "paradigm", "holistic", "robust and scalable", "best-in-class",
    "world-class", "rapidly evolving", "in the realm of", "it's not just", "not only", "furthermore",
    "moreover", "additionally,", "align perfectly", "perfect fit", "deeply resonates", "resonates with me",
]

_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF⭐✅❌✔]")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9+#./-]*")


# ---------------------------------------------------------------- AI-style phrasing
def ai_phrase_hits(text: str, extra: list[str] | None = None) -> list[str]:
    hits = []
    low = text.lower()
    for p in AI_PHRASES + [e.lower() for e in (extra or [])]:
        if re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", low):
            hits.append(p)
    if text.count("—") >= 3:
        hits.append("em dashes (—) used heavily")
    return hits


# ---------------------------------------------------------------- format (ATS-safe)
def format_warnings(md: str) -> list[str]:
    out = []
    lines = md.splitlines()
    if any(re.match(r"^\s*\|.*\|\s*$", l) for l in lines):
        out.append("Format: the resume has a table. ATS parsers often scramble tables; use plain lines.")
    if re.search(r"!\[|<img|<table|<div|<span", md, re.I):
        out.append("Format: images or HTML in the resume; keep it plain text with bold and bullets only.")
    if _EMOJI.search(md):
        out.append("Format: icons or emoji in the resume; parsers can drop or garble them.")
    heads = [l.lstrip("#").strip() for l in lines if l.startswith("#")]
    for name, rx in STANDARD_SECTIONS.items():
        if not any(rx.search(h) for h in heads):
            out.append(f"Format: no standard '{name.title()}' heading; parsers look for standard section names.")
    if re.search(r"\t", md) or re.search(r"\S {6,}\S", md):
        out.append("Format: spaces or tabs used to line text up in columns; parsers read it as one jumbled line.")
    return out


# ---------------------------------------------------------------- structure helpers
def sections(md: str) -> list[tuple[str, list[str]]]:
    """[(heading, lines)] in order; text before the first ## heading is under ''."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in md.splitlines():
        if line.startswith("## ") or (line.startswith("# ") and out[-1][1]):
            out.append((line.lstrip("#").strip(), []))
        else:
            out[-1][1].append(line)
    return out


def top_third(md: str, bullets_after_summary: int = 3) -> str:
    """What a recruiter reads in the first scan: name/headline block, summary, and the first few
    experience bullets."""
    secs = sections(md)
    parts = []
    for head, body in secs:
        if head == "" or (head and STANDARD_SECTIONS["summary"].search(head)):
            parts.append(head + "\n" + "\n".join(body))
    for head, body in secs:
        if head and STANDARD_SECTIONS["experience"].search(head):
            bullets = [l for l in body if re.match(r"^\s*[-*•]\s+", l)][:bullets_after_summary]
            parts.append("\n".join(bullets))
            break
    return "\n".join(parts)


def summary_words(md: str) -> int:
    for head, body in sections(md):
        if head and STANDARD_SECTIONS["summary"].search(head):
            return len(_WORD.findall(" ".join(body)))
    return 0


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9+#]+", " ", s.lower()).strip()


def top_third_gaps(md: str, requirements: list[dict], n: int = 3) -> list[str]:
    """Top must-have requirements (from the evidence map) that none of their keywords show in the top third."""
    head = _norm(top_third(md))
    must = [r for r in requirements if r.get("priority") == "must" and r.get("status") != "gap"][:n]
    missing = []
    for r in must:
        kws = [k for k in (r.get("keywords") or []) if k.strip()] or [r.get("requirement", "")]
        if not any(_norm(k) and _norm(k) in head for k in kws):
            missing.append(r.get("requirement", ""))
    return missing


ALIASES = {
    "model context protocol": ["mcp"], "mcp": ["model context protocol"],
    "retrieval-augmented generation": ["rag"], "rag": ["retrieval", "retrieval-augmented"],
    "large language models": ["llm"], "llm": ["large language model"], "kubernetes": ["k8s"],
    "javascript": ["typescript", "js"], "typescript": ["javascript", "ts"], "amazon web services": ["aws"],
    "google cloud": ["gcp"], "gcp": ["google cloud"], "ci/cd": ["ci", "cd", "pipeline"],
}


def _stem(w: str) -> str:
    return (w[:-1] if len(w) > 3 and w.endswith("s") else w)[:5]


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in _norm(text).split() if len(w) > 2}


def _is_named_tech(item: str) -> bool:
    """A named technology (Java, C#, Next.js, Amazon S3 Vectors, LangGraph), not an activity phrase
    ("use-case prioritization"). Those are what a skills test or screener probes."""
    words = item.split()
    if len(words) > 4:
        return False
    return bool(re.search(r"[A-Z].*[A-Z]|\d|[+#]|\.[a-z]", item) or (len(words) <= 2 and item[:1].isupper()
                and not re.search(r"\b(?:and|of|for|the|with|to)\b", item)))


def _backed(item: str, rest: str, rest_stems: set[str]) -> bool:
    n = _norm(item)
    if not n or n in rest:
        return True
    if any(_norm(a) in rest for a in ALIASES.get(n, [])):
        return True
    content = [w for w in n.split() if len(w) > 2]
    return bool(content) and all(_stem(w) in rest_stems for w in content)


def unbacked_skills(md: str) -> list[str]:
    """Named technologies listed in a skills section that nothing else in the resume (experience, projects,
    education, certifications, publications) mentions."""
    skills_lines, other = [], []
    for head, body in sections(md):
        (skills_lines if head and STANDARD_SECTIONS["skills"].search(head) else other).extend(body)
    if not skills_lines:
        return []
    rest_text = "\n".join(other)
    rest, rest_stems = _norm(rest_text), _stems(rest_text)
    found = []
    for line in skills_lines:
        line = re.sub(r"^\s*[-*•]\s+", "", line)
        line = re.sub(r"\*\*[^*]+:\*\*|^[^:,()]{0,60}:", "", line)       # drop "**Category:**" labels
        line = line.replace("(", ",").replace(")", ",").replace("/", ",")
        for item in re.split(r",|·|;|\|", line):
            item = item.strip(" .*")
            if 1 <= len(item) <= 40 and _is_named_tech(item) and not _backed(item, rest, rest_stems):
                if item not in found:
                    found.append(item)
    return found


def bullets_with_outcomes(md: str) -> tuple[int, int]:
    """(bullets with a number or explicit result, total experience bullets)."""
    total = with_out = 0
    for head, body in sections(md):
        if head and STANDARD_SECTIONS["experience"].search(head):
            for l in body:
                if re.match(r"^\s*[-*•]\s+", l):
                    total += 1
                    if re.search(r"\d|\b(?:reduc|increas|cut|sav|grew|improv|raised|lower|faster|launch|"
                                 r"released|in production|adopted|now live|live in|deployed)\w*", l, re.I):
                        with_out += 1
    return with_out, total


# ---------------------------------------------------------------- what an ATS actually reads
def docx_text(path) -> str:
    import docx
    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs]
    for sec in d.sections:                       # header/footer text is often skipped by parsers
        parts.extend(p.text for p in sec.header.paragraphs)
    return "\n".join(parts)


def ats_readback_warnings(path, profile) -> list[str]:
    """Read the .docx the way a parser does (plain paragraph text) and confirm the essentials survive."""
    import docx
    d = docx.Document(str(path))
    out = []
    if d.tables:
        out.append("ATS read-back: the .docx contains tables; their text may be read out of order.")
    if any(p.text.strip() for s in d.sections for p in list(s.header.paragraphs) + list(s.footer.paragraphs)):
        out.append("ATS read-back: text in the page header/footer is often ignored; keep contact info in the body.")
    body = "\n".join(p.text for p in d.paragraphs)
    norm = _norm(body)
    must = [("name", profile.name), ("email", profile.email), ("phone", profile.phone)]
    for e in profile.experience:
        must += [("employer", e.get("company", "")), ("title", e.get("title", ""))]
    for label, value in must:
        if value and _norm(value) not in norm:
            out.append(f"ATS read-back: your {label} \"{value}\" isn't in the resume text.")
    return out


def run_all(md: str, cover: str, answers: dict, requirements: list[dict], max_summary_words: int = 60,
            extra_phrases: list[str] | None = None) -> list[str]:
    w = format_warnings(md)
    n = summary_words(md)
    if n > max_summary_words:
        w.append(f"Top third: the summary is {n} words; keep it under {max_summary_words} so it's read in the "
                 f"first scan.")
    gaps = top_third_gaps(md, requirements)
    if gaps:
        w.append("Top third: these top requirements don't show in the headline, summary or first bullets: "
                 + "; ".join(gaps))
    ub = unbacked_skills(md)
    if ub:
        w.append("Skills nothing else on the resume demonstrates (be ready to prove them, or cut them): "
                 + ", ".join(ub[:20]) + (" ..." if len(ub) > 20 else ""))
    have, total = bullets_with_outcomes(md)
    if total and have / total < 0.5:
        w.append(f"Evidence: {have} of {total} experience bullets state an outcome or metric. Screeners now look "
                 f"for verifiable results; see profile suggestions.")
    for where, text in (("resume", md), ("cover letter", cover), ("form answers", "\n".join(answers.values()))):
        hits = ai_phrase_hits(text, extra_phrases)
        if hits:
            w.append(f"Phrasing ({where}) reads like stock AI text: " + ", ".join(hits))
    return w

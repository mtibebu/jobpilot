"""ATS match score: how a resume reads to applicant tracking systems and resume match checkers.

Popular match checkers (Jobscan, Resume Worded, SkillSyncer and the matching built into some ATSs) don't
just look for the posting's keywords. They parse the file, then weigh hard skills (and how often the posting
repeats them), the job title, soft skills, education, years of experience, and whether the document is
searchable: contact details, standard section headings, no tables or graphics, consistent dates. This module
scores a resume the same way, locally and for free, so tailoring can aim at the 90-95 band those tools treat
as a strong match.

Two numbers come out of it:
  - score:   0-100, the match as a checker would compute it
  - ceiling: the highest score a TRUTHFUL resume can reach for this job. Skills the posting asks for that your
             profile doesn't support can't be added, so they cap it. JobPilot never adds them to chase points.

Scores from real ATSs differ by vendor (many don't score at all; recruiters search and filter instead), so
treat this as a strong, explainable proxy, not a vendor's number.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

from . import quality

# ---------------------------------------------------------------- vocabularies
# Hard skills: a broad list of named tools, platforms, methods and domains. Postings are also scanned for
# tech-looking tokens (PyTorch, C++, Next.js, S3) and for the keywords the evidence map extracted.
HARD_SKILLS = """
python java javascript typescript go golang rust scala kotlin swift c c++ c# ruby php r matlab sql nosql bash
html css react angular vue next.js node.js express django flask fastapi spring .net graphql rest grpc
microservices api apis sdk event-driven serverless distributed systems system design
aws azure gcp google cloud amazon web services lambda s3 ec2 ecs eks dynamodb sagemaker bedrock vertex ai
azure openai kubernetes docker terraform cloudformation helm ansible jenkins github actions gitlab ci/cd devops
mlops llmops observability monitoring logging datadog prometheus grafana opentelemetry
postgresql postgres mysql mongodb redis elasticsearch opensearch snowflake bigquery redshift databricks spark
pyspark hadoop kafka airflow dbt etl elt data pipelines data engineering data warehouse data lake
machine learning deep learning nlp natural language processing computer vision reinforcement learning
statistics forecasting recommendation systems ranking classification regression clustering time series
pytorch tensorflow keras jax scikit-learn pandas numpy hugging face transformers xgboost
llm llms large language models generative ai genai rag retrieval-augmented generation embeddings
vector database vector search semantic search prompt engineering fine-tuning rlhf evaluation evals
agents agentic ai multi-agent tool use function calling model context protocol mcp langchain langgraph
llamaindex openai anthropic claude gemini mistral pinecone weaviate qdrant chroma faiss pgvector
a/b testing experimentation product analytics tableau power bi looker excel
security iam oauth sso encryption compliance soc 2 hipaa gdpr pci fedramp zero trust
solution architecture enterprise architecture technical architecture cloud architecture pre-sales
proof of concept poc requirements gathering technical discovery integrations customer onboarding
agile scrum jira product management roadmap
""".split("\n")
_HARD = sorted({t.strip() for line in HARD_SKILLS for t in re.split(r"\s{2,}|(?<=\w)\s(?=\w)", line)
                if t.strip()}, key=len, reverse=True)
# Multi-word skills (the split above breaks them up, so list them explicitly)
_HARD_PHRASES = [
    "distributed systems", "system design", "google cloud", "amazon web services", "vertex ai", "azure openai",
    "github actions", "data pipelines", "data engineering", "data warehouse", "data lake", "machine learning",
    "deep learning", "natural language processing", "computer vision", "reinforcement learning",
    "recommendation systems", "time series", "hugging face", "large language models", "generative ai",
    "retrieval-augmented generation", "vector database", "vector search", "semantic search",
    "prompt engineering", "agentic ai", "tool use", "function calling", "model context protocol",
    "a/b testing", "product analytics", "power bi", "soc 2", "zero trust", "solution architecture",
    "enterprise architecture", "technical architecture", "cloud architecture", "proof of concept",
    "requirements gathering", "technical discovery", "customer onboarding", "product management",
    "event-driven", "multi-agent",
]
_HARD_WORDS = {w for line in HARD_SKILLS for w in line.split()} - {
    "data", "systems", "design", "cloud", "web", "services", "learning", "testing", "management", "product",
    "a", "of", "use", "search", "time", "series", "power", "zero", "trust", "proof", "concept", "customer",
    "technical", "requirements", "gathering", "discovery", "onboarding", "architecture", "solution",
    "enterprise", "pipelines", "engineering", "warehouse", "lake", "vision", "computer", "natural", "language",
    "processing", "deep", "machine", "reinforcement", "recommendation", "hugging", "face", "large", "models",
    "generative", "vector", "database", "semantic", "prompt", "agentic", "function", "calling", "model",
    "context", "protocol", "analytics", "bi", "soc", "2", "distributed", "google", "amazon", "actions",
    "github", "openai", "vertex", "event-driven", "multi-agent", "retrieval-augmented", "generation",
    "c", "r", "go",
}

SOFT_SKILLS = [
    "communication", "collaboration", "leadership", "stakeholder management", "problem solving",
    "problem-solving", "mentoring", "mentorship", "presentation", "presenting", "negotiation", "ownership",
    "customer-facing", "cross-functional", "teamwork", "adaptability", "critical thinking", "influence",
    "executive presence", "storytelling", "written communication", "verbal communication", "coaching",
    "relationship building", "prioritization", "time management", "attention to detail", "curiosity",
]

DEGREES = [("phd", 4, r"\bph\.?\s?d\b|\bdoctorate\b|\bdoctoral\b"),
           ("master", 3, r"\bmaster'?s?\b|\bm\.?s\.?\b(?!\s*(?:office|word|excel))|\bmba\b|\bm\.?eng\b"),
           ("bachelor", 2, r"\bbachelor'?s?\b|\bb\.?s\.?c?\b|\bb\.?a\.?\b|\bundergraduate degree\b"),
           ("associate", 1, r"\bassociate'?s? degree\b")]

ACRONYMS = {  # spelled out <-> short form; checkers often match only the form the posting uses
    "retrieval-augmented generation": "rag", "large language models": "llms", "model context protocol": "mcp",
    "natural language processing": "nlp", "amazon web services": "aws", "google cloud": "gcp",
    "machine learning": "ml", "artificial intelligence": "ai", "continuous integration": "ci",
    "kubernetes": "k8s", "proof of concept": "poc", "generative ai": "genai",
}
_ALIAS = {**{k: v for k, v in ACRONYMS.items()}, **{v: k for k, v in ACRONYMS.items()}}

_STOP_CAPS = {"US", "USA", "EEO", "EEOC", "PTO", "OK", "FAQ", "CEO", "CTO", "CFO", "VP", "HR", "ID", "IT", "LLC",
              "INC", "THE", "AND", "OR", "WE", "OUR", "YOU", "N/A", "TBD", "ETC", "I", "II", "III", "IV", "AM", "PM",
              "ADA", "DEI", "W2", "PST", "EST", "NYC", "SF", "LA", "DC", "UK", "EU"}


# ---------------------------------------------------------------- report model
class Keyword(BaseModel):
    term: str
    kind: str                     # hard | soft | cert
    in_job: int                   # times the posting mentions it
    must: bool = False            # appears in a must-have requirement
    in_resume: int = 0
    supported: bool = True        # your profile backs it, so it can truthfully go on the resume


class Category(BaseModel):
    name: str
    points: float
    max_points: float
    notes: list[str] = Field(default_factory=list)


class AtsReport(BaseModel):
    score: int
    ceiling: int
    target_low: int = 90
    target_high: int = 95
    categories: list[Category]
    matched: list[str] = Field(default_factory=list)
    missing_supported: list[str] = Field(default_factory=list)    # in your profile, not on this resume: add
    missing_unsupported: list[str] = Field(default_factory=list)  # real gaps: never added
    overused: list[str] = Field(default_factory=list)             # keyword stuffing: checkers and humans penalize
    fixes: list[str] = Field(default_factory=list)                # what would raise the score, most points first
    keywords: list[Keyword] = Field(default_factory=list)

    @property
    def in_band(self) -> bool:
        return self.score >= self.target_low

    def summary(self) -> str:
        cap = f", ceiling {self.ceiling}" if self.ceiling < 100 else ""
        return f"ATS match {self.score}/100{cap} (target {self.target_low}-{self.target_high})"


# ---------------------------------------------------------------- helpers
def _norm(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9+#./ -]+", " ", s.lower()).replace("/", " / ") + " "


def _count(term: str, text_n: str) -> int:
    t = re.escape(term.lower()).replace(r"\ ", r"[\s-]+").replace(r"\-", r"[\s-]?")
    return len(re.findall(rf"(?<![a-z0-9+#]){t}(?![a-z0-9+#])", text_n))


def _count_any(term: str, text_n: str) -> int:
    """Occurrences of a term or its acronym/spelled-out form."""
    n = _count(term, text_n)
    alt = _ALIAS.get(term.lower())
    return n + (_count(alt, text_n) if alt else 0)


def _tech_tokens(text: str) -> set[str]:
    """Tech-looking tokens a fixed list would miss: PyTorch, Next.js, C++, S3, GPT-4, BigQuery."""
    out = set()
    for m in re.finditer(r"(?<![\w.+#])([A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+|[+#]+)*)(?![\w+#])", text):
        w = m.group(1)
        if len(w) < 2 or w.upper() in _STOP_CAPS:
            continue
        camel = re.search(r"[a-z][A-Z]", w) and not re.fullmatch(r"[A-Z][a-z]+", w)
        if camel or re.search(r"[+#]|\.[a-z]|\d", w) or (w.isupper() and 2 <= len(w) <= 6):
            out.add(w)
    return out


def job_keywords(description: str, title: str = "", requirements: list[dict] | None = None,
                 limit: int = 30) -> list[Keyword]:
    """The keywords a checker would extract from this posting, most important first."""
    jd = _norm(description)
    must_text = _norm(" ".join(r.get("requirement", "") + " " + " ".join(r.get("keywords", []))
                               for r in (requirements or []) if r.get("priority") == "must"))
    found: dict[str, Keyword] = {}

    def add(term: str, kind: str):
        key = term.lower().strip()
        if not key or key in found or _ALIAS.get(key) in found:
            return
        n = _count_any(key, jd)
        if n == 0 and not (requirements and _count_any(key, must_text)):
            return
        found[key] = Keyword(term=term.strip(), kind=kind, in_job=max(n, 1), must=_count_any(key, must_text) > 0)

    for p in _HARD_PHRASES:
        add(p, "hard")
    for w in _HARD_WORDS:
        add(w, "hard")
    for tok in _tech_tokens(description):
        add(tok, "hard")
    for r in requirements or []:                       # Claude's extraction from the evidence map
        for k in r.get("keywords", []):
            if 1 <= len(k.split()) <= 4 and k.lower() not in {s.lower() for s in SOFT_SKILLS}:
                add(k, "hard")
    for s in SOFT_SKILLS:
        add(s, "soft")
    for m in re.finditer(r"\b((?:AWS|Azure|Google Cloud|GCP|Kubernetes|CKA|CKAD|PMP|CISSP|Security\+|"
                         r"Scrum|Salesforce)[\w\s-]{0,30}?(?:Certified|Certification|Professional|Associate|"
                         r"Specialty|Architect))\b", description):
        add(m.group(1), "cert")
    # a keyword contained in a longer one already found ("learning" in "machine learning") is dropped
    terms = sorted(found, key=len, reverse=True)
    for t in terms:
        if any(t != o and re.search(rf"(?<![a-z]){re.escape(t)}(?![a-z])", o) and found[o].in_job >= found[t].in_job
               for o in terms if o in found):
            found.pop(t, None)
    ranked = sorted(found.values(), key=lambda k: (k.kind != "hard", -(k.must * 3 + min(k.in_job, 4))))
    return ranked[:limit]


def _years_required(description: str) -> int | None:
    yrs = [int(m.group(1)) for m in re.finditer(r"\b(\d{1,2})\s*\+?\s*(?:or more\s+)?years?\b", description, re.I)]
    yrs = [y for y in yrs if 1 <= y <= 25]
    return min(yrs) if yrs else None


def _profile_years(profile) -> int | None:
    starts = []
    for e in getattr(profile, "experience", []) or []:
        m = re.search(r"(19|20)\d{2}", str(e.get("start", "")))
        if m:
            starts.append(int(m.group(0)))
    return (date.today().year - min(starts)) if starts else None


def _degree_level(text: str) -> int:
    t = text.lower()
    return max((lvl for _, lvl, rx in DEGREES if re.search(rx, t)), default=0)


def _degree_required(description: str) -> int:
    """Lowest degree level the posting asks for (0 if none)."""
    t = description.lower()
    levels = [lvl for _, lvl, rx in DEGREES if re.search(rx + r".{0,60}\b(?:degree|in|or)\b", t)
              or re.search(rx + r"\s+degree", t)]
    return min(levels) if levels else 0


def _title_core(title: str) -> str:
    t = re.sub(r"\(.*?\)|[-–—,|].*$", " ", title)               # drop "(Remote)", "- New York"
    t = re.sub(r"\b(?:senior|sr\.?|staff|principal|lead|junior|jr\.?|i{1,3}|iv|founding|remote|hybrid)\b",
               " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip().lower()


def _profile_text(profile) -> str:
    if profile is None:
        return ""
    d = profile.model_dump(exclude={"standard_answers", "email", "phone"})
    parts = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif x:
            parts.append(str(x))
    walk(d)
    return " ".join(parts)


# ---------------------------------------------------------------- the score
WEIGHTS = {"hard": 45, "title": 10, "soft": 5, "education": 5, "experience": 5, "searchability": 20,
           "recruiter": 10}


def score(resume_md: str, job, profile=None, requirements: list[dict] | None = None,
          docx_path: Path | str | None = None, max_summary_words: int = 60,
          target: tuple[int, int] = (90, 95)) -> AtsReport:
    text_n = _norm(resume_md)
    prof_n = _norm(_profile_text(profile)) if profile is not None else text_n
    kws = job_keywords(job.description, job.title, requirements)
    cats: list[Category] = []
    fixes: list[tuple[float, str]] = []

    # 1. hard skills: weighted coverage; repeated / must-have keywords count more and want repeating
    hard = [k for k in kws if k.kind in ("hard", "cert")]
    got = tot = cap = 0.0
    matched, miss_sup, miss_unsup, overused = [], [], [], []
    for k in hard:
        k.in_resume = _count_any(k.term, text_n)
        k.supported = k.in_resume > 0 or _count_any(k.term, prof_n) > 0 or quality._backed(
            k.term, prof_n, quality._stems(prof_n))
        w = 1.0 + (1.0 if k.must else 0) + min(k.in_job - 1, 2) * 0.5
        want = 2 if (k.in_job >= 2 or k.must) else 1
        credit = min(k.in_resume, want) / want
        tot += w
        got += w * credit
        cap += w if k.supported else 0
        if k.in_resume:
            matched.append(k.term)
        elif k.supported:
            miss_sup.append(k.term)
        else:
            miss_unsup.append(k.term)
        # stuffing: far more mentions than the posting has, not counting the job title itself
        in_titles = _count(_title_core(job.title), text_n) if k.term.lower() in _title_core(job.title) else 0
        if k.in_resume - in_titles > max(5, 2 * k.in_job + 2):
            overused.append(f"{k.term} ({k.in_resume}x)")
    hs = WEIGHTS["hard"] * (got / tot if tot else 1)
    hs_cap = WEIGHTS["hard"] * (cap / tot if tot else 1)
    notes = [f"{len(matched)} of {len(hard)} hard skills from the posting"]
    if miss_sup:
        fixes.append((WEIGHTS["hard"] - hs, "Add skills your profile supports but this resume doesn't show, in the "
                      "posting's wording, inside real bullets: " + ", ".join(miss_sup[:12])))
    thin = [k.term for k in hard if k.in_resume == 1 and (k.in_job >= 2 or k.must)]
    if thin:
        fixes.append((len(thin) * 0.8, "Mention these key skills twice (summary or skills, and a bullet that "
                      "shows them in use): " + ", ".join(thin[:10])))
    cats.append(Category(name="Hard skills", points=hs, max_points=WEIGHTS["hard"], notes=notes))

    # 2. job title
    core = _title_core(job.title)
    head = _norm("\n".join(resume_md.splitlines()[:6]))
    if core and _count(core, head):
        ts, tn = WEIGHTS["title"], "the posting's title is in your headline"
    elif core and _count(core, text_n):
        ts, tn = WEIGHTS["title"] * 0.7, "the posting's title appears, but not in your headline"
        fixes.append((WEIGHTS["title"] * 0.3, f"Put \"{core.title()}\" in your headline, if it describes you"))
    else:
        words = [w for w in core.split() if len(w) > 2]
        hit = sum(1 for w in words if f" {w}" in head)
        ts = WEIGHTS["title"] * (0.5 * hit / len(words) if words else 0)
        tn = "the posting's title isn't on the resume"
        fixes.append((WEIGHTS["title"] - ts, f"Use the posting's title (\"{core.title()}\") in your headline or "
                      "summary, if it's a truthful description of your work"))
    cats.append(Category(name="Job title", points=ts, max_points=WEIGHTS["title"], notes=[tn]))

    # 3. soft skills
    soft = [k for k in kws if k.kind == "soft"]
    for k in soft:
        k.in_resume = _count_any(k.term, text_n)
    ss = WEIGHTS["soft"] * (sum(1 for k in soft if k.in_resume) / len(soft) if soft else 1)
    miss_soft = [k.term for k in soft if not k.in_resume]
    if miss_soft:
        fixes.append((WEIGHTS["soft"] - ss, "Show these soft skills through what you did (not as a list): "
                      + ", ".join(miss_soft[:6])))
    cats.append(Category(name="Soft skills", points=ss, max_points=WEIGHTS["soft"],
                         notes=[f"{len(soft) - len(miss_soft)} of {len(soft)} soft skills"]))

    # 4. education
    need = _degree_required(job.description)
    have_resume, have_profile = _degree_level(resume_md), _degree_level(_profile_text(profile)) if profile else 0
    if not need or have_resume >= need:
        es, en, es_cap = WEIGHTS["education"], "meets the stated education", WEIGHTS["education"]
    elif have_profile >= need:
        es, en, es_cap = 0, "your degree isn't on this resume", WEIGHTS["education"]
        fixes.append((WEIGHTS["education"], "List your degree in a standard Education section"))
    else:
        es, en, es_cap = WEIGHTS["education"] * 0.4, "below the stated degree (often 'or equivalent experience')", \
            WEIGHTS["education"] * 0.4
    cats.append(Category(name="Education", points=es, max_points=WEIGHTS["education"], notes=[en]))

    # 5. years of experience: stated explicitly, since parsers look for "N years"
    req_y = _years_required(job.description)
    prof_y = _profile_years(profile) if profile else None
    stated = [int(m.group(1)) for m in re.finditer(r"\b(\d{1,2})\+?\s*years?\b", resume_md, re.I)]
    ex_cap = WEIGHTS["experience"]
    if not req_y:
        xs, xn = WEIGHTS["experience"], "no years requirement"
    elif stated and max(stated) >= req_y:
        xs, xn = WEIGHTS["experience"], f"states {max(stated)}+ years (asks {req_y}+)"
    elif prof_y and prof_y >= req_y:
        xs, xn = WEIGHTS["experience"] * 0.5, f"asks {req_y}+ years; your history covers it but the resume doesn't say"
        fixes.append((WEIGHTS["experience"] * 0.5, f"State your years of experience in the summary (the posting "
                      f"asks for {req_y}+), using the number your work history supports"))
    else:
        xs, xn = WEIGHTS["experience"] * 0.3, f"asks {req_y}+ years"
        ex_cap = WEIGHTS["experience"] * 0.3
    cats.append(Category(name="Experience", points=xs, max_points=WEIGHTS["experience"], notes=[xn]))

    # 6. searchability: contact details, headings, format, dates, length, the .docx itself
    sn, sp = [], 0.0
    top = "\n".join(resume_md.splitlines()[:5])
    contact = {"email": bool(re.search(r"[\w.+-]+@[\w-]+\.\w+", top)),
               "phone": bool(re.search(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", top)),
               "location": bool(re.search(r",\s*[A-Z]{2}\b|remote", top, re.I)),
               "LinkedIn": "linkedin.com" in top.lower()}
    sp += 5 * sum(contact.values()) / len(contact)
    lacking = [k for k, v in contact.items() if not v]
    if lacking:
        sn.append("contact line lacks " + ", ".join(lacking))
        fixes.append((5 * len(lacking) / 4, "Put " + ", ".join(lacking) + " in the contact line at the top"))
    heads = {h.lower() for h, _ in quality.sections(resume_md)}
    std = {k: any(rx.search(h) for h in heads) for k, rx in quality.STANDARD_SECTIONS.items()}
    sp += 5 * sum(std.values()) / len(std)
    if not all(std.values()):
        missing = [k for k, v in std.items() if not v]
        sn.append("missing standard headings: " + ", ".join(missing))
        fixes.append((5 * len(missing) / len(std), "Use standard section headings: " + ", ".join(missing)))
    fmt = quality.format_warnings(resume_md)
    fmt_pts = max(0.0, 6 - 2 * len(fmt))
    if docx_path:
        rb = quality.ats_readback_warnings(Path(docx_path), profile) if profile is not None else []
        fmt_pts = max(0.0, fmt_pts - 2 * len(rb))
        fmt += rb
    sp += fmt_pts
    for f in fmt:
        sn.append(f)
        fixes.append((2, "Format: " + f))
    dates = re.findall(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}\b|"
                       r"\b\d{1,2}/\d{4}\b|\b(?:19|20)\d{2}\b", resume_md)
    styles = {("month" if re.match(r"[A-Za-z]", d) else "numeric" if "/" in d else "year") for d in dates}
    styles.discard("year") if "month" in styles else None
    sp += 2 if len(styles) <= 1 else 1
    if len(styles) > 1:
        fixes.append((1, "Use one date format throughout (e.g. 'Mar 2019 – Present')"))
    n_words = len(re.findall(r"\b\w+\b", resume_md))
    sp += 2 if 400 <= n_words <= 1100 else 1
    if n_words < 400:
        fixes.append((1, f"Resume is {n_words} words; parsers and recruiters expect about 450-900"))
    elif n_words > 1100:
        fixes.append((1, f"Resume is {n_words} words; trim toward 900 (two pages)"))
    cats.append(Category(name="Searchability", points=sp, max_points=WEIGHTS["searchability"], notes=sn or ["clean"]))

    # 7. recruiter checks: results, summary length, clichés, keywords in the top third, no stuffing
    rp, rn = 0.0, []
    with_out, n_bullets = quality.bullets_with_outcomes(resume_md)
    want_out = min(5, max(1, n_bullets // 2)) if n_bullets else 1
    rp += 4 * min(with_out, want_out) / want_out
    if with_out < want_out:
        rn.append(f"{with_out} bullets with measurable results (aim for {want_out}+)")
        fixes.append((4 * (want_out - with_out) / want_out, "Add measurable results to more bullets, only numbers "
                      "you can verify (see the evidence map's profile suggestions)"))
    sw = quality.summary_words(resume_md)
    rp += 2 if sw <= max_summary_words else 1
    if sw > max_summary_words:
        fixes.append((1, f"Shorten the summary to {max_summary_words} words or fewer ({sw} now)"))
    cl = quality.ai_phrase_hits(resume_md)
    rp += 2 if not cl else 1
    if cl:
        fixes.append((1, "Replace stock phrases: " + ", ".join(cl[:5])))
    tt = _norm(quality.top_third(resume_md))
    top_terms = [k for k in hard if k.must or k.in_job >= 2][:6]
    in_top = sum(1 for k in top_terms if _count_any(k.term, tt))
    rp += 2 * (in_top / len(top_terms) if top_terms else 1)
    if top_terms and in_top < len(top_terms):
        fixes.append((2 * (len(top_terms) - in_top) / len(top_terms), "Get the top requirements into the top third "
                      "(headline, summary, first bullets): " + ", ".join(k.term for k in top_terms
                                                                         if not _count_any(k.term, tt))))
    if overused:
        rp = max(0.0, rp - 2)
        rn.append("keyword stuffing: " + ", ".join(overused))
        fixes.append((2, "Cut repetition (checkers and recruiters penalize stuffing): " + ", ".join(overused)))
    cats.append(Category(name="Recruiter checks", points=rp, max_points=WEIGHTS["recruiter"], notes=rn or ["good"]))

    total = sum(c.points for c in cats)
    # Truthful ceiling: everything fixable fixed, unsupported skills and real gaps left as they are
    ceiling = hs_cap + WEIGHTS["title"] + WEIGHTS["soft"] + es_cap + ex_cap + WEIGHTS["searchability"] + \
        WEIGHTS["recruiter"]
    if miss_unsup:
        fixes.append((0, "Not added (your profile doesn't show them; they cap the score at "
                      f"{round(ceiling)}): " + ", ".join(miss_unsup[:10])))
    return AtsReport(score=round(total), ceiling=min(100, round(ceiling)), target_low=target[0],
                     target_high=target[1], categories=cats, matched=matched, missing_supported=miss_sup,
                     missing_unsupported=miss_unsup, overused=overused,
                     fixes=[f for _, f in sorted(fixes, key=lambda x: -x[0])], keywords=kws)


def report_markdown(rep: AtsReport) -> str:
    L = [f"## {rep.summary()}", ""]
    L += ["| Category | Points | Notes |", "|---|---|---|"]
    L += [f"| {c.name} | {c.points:.1f} / {c.max_points:.0f} | {'; '.join(c.notes)} |" for c in rep.categories]
    if rep.matched:
        L += ["", "**Matched:** " + ", ".join(rep.matched)]
    if rep.missing_supported:
        L += ["", "**In your profile, not on this resume:** " + ", ".join(rep.missing_supported)]
    if rep.missing_unsupported:
        L += ["", "**Not in your profile (never added; these cap the score):** " + ", ".join(rep.missing_unsupported)]
    if rep.fixes:
        L += ["", "**To raise it:**"] + [f"- {f}" for f in rep.fixes[:10]]
    L += ["", "_A local score modelled on common resume match checkers. Real ATS vendors differ; many rank or "
              "filter by keyword searches rather than a single score._"]
    return "\n".join(L)

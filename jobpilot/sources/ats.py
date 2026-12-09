"""Public ATS job-board APIs. These are documented, unauthenticated, read-only endpoints."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone

import httpx

from ..models import Job

UA = {"User-Agent": "jobpilot/0.1 (personal job search)"}
TIMEOUT = httpx.Timeout(30.0)

GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
GREENHOUSE_ONE = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{id}"
LEVER = "https://api.lever.co/v0/postings/{slug}"
LEVER_ONE = "https://api.lever.co/v0/postings/{slug}/{id}"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/{slug}"

_TAG = re.compile(r"<[^>]+>")


def html_to_text(s: str) -> str:
    s = html.unescape(s or "")              # Greenhouse double-escapes
    s = re.sub(r"<(br|/p|/li|/h\d)\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<li[^>]*>", "• ", s, flags=re.I)
    s = _TAG.sub("", s)
    s = html.unescape(s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _is_remote(*parts: str) -> bool | None:
    t = " ".join(p for p in parts if p).lower()
    if not t:
        return None
    return "remote" in t


def fetch_greenhouse(slug: str, company: str, client: httpx.Client | None = None) -> list[Job]:
    c = client or httpx.Client(headers=UA, timeout=TIMEOUT)
    r = c.get(GREENHOUSE.format(slug=slug), params={"content": "true"})
    r.raise_for_status()
    out = []
    for j in r.json().get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        desc = html_to_text(j.get("content", ""))
        out.append(Job(
            source="greenhouse", external_id=f"{slug}/{j['id']}", company=company, title=j["title"],
            location=loc, remote=_is_remote(loc), url=j["absolute_url"], apply_url=j["absolute_url"],
            ats="greenhouse", description=desc, salary=_salary_from_text(desc),
            posted_at=j.get("first_published") or j.get("updated_at", ""),
        ))
    return out


def fetch_lever(slug: str, company: str, client: httpx.Client | None = None) -> list[Job]:
    c = client or httpx.Client(headers=UA, timeout=TIMEOUT)
    r = c.get(LEVER.format(slug=slug), params={"mode": "json"})
    r.raise_for_status()
    out = []
    for j in r.json():
        cat = j.get("categories") or {}
        loc = cat.get("location", "") or ", ".join(cat.get("allLocations") or [])
        parts = [j.get("descriptionPlain", "")]
        for lst in j.get("lists") or []:
            parts.append(f"{lst.get('text','')}\n{html_to_text(lst.get('content',''))}")
        parts.append(j.get("additionalPlain", ""))
        sr = j.get("salaryRange") or {}
        salary = f"{sr.get('currency','')} {sr.get('min','')}-{sr.get('max','')} {sr.get('interval','')}".strip() if sr else ""
        created = j.get("createdAt")
        out.append(Job(
            source="lever", external_id=f"{slug}/{j['id']}", company=company, title=j["text"],
            location=loc, remote=(j.get("workplaceType") == "remote") or _is_remote(loc),
            url=j["hostedUrl"], apply_url=j.get("applyUrl") or j["hostedUrl"] + "/apply", ats="lever",
            description="\n\n".join(p for p in parts if p).strip(), salary=salary,
            posted_at=datetime.fromtimestamp(created / 1000, timezone.utc).isoformat() if created else "",
        ))
    return out


def fetch_ashby(slug: str, company: str, client: httpx.Client | None = None) -> list[Job]:
    c = client or httpx.Client(headers=UA, timeout=TIMEOUT)
    r = c.get(ASHBY.format(slug=slug), params={"includeCompensation": "true"})
    r.raise_for_status()
    out = []
    for j in r.json().get("jobs", []):
        if j.get("isListed") is False:
            continue
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        loc = j.get("location", "")
        out.append(Job(
            source="ashby", external_id=f"{slug}/{j['id']}", company=company, title=j["title"],
            location=loc, remote=j.get("isRemote") if j.get("isRemote") is not None else _is_remote(loc),
            url=j["jobUrl"], apply_url=j.get("applyUrl") or j["jobUrl"] + "/application", ats="ashby",
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
            salary=comp, posted_at=j.get("publishedAt", ""),
        ))
    return out


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}


def slug_candidates(name: str, slug: str = "") -> list[str]:
    import unicodedata
    base = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"\b(inc|llc|ltd|corp|co|ai|labs|technologies|the)\b\.?", " ", base).strip()
    words = re.findall(r"[a-z0-9]+", base) or re.findall(r"[a-z0-9]+", name.lower())
    full = re.findall(r"[a-z0-9]+", name.lower())
    out = [slug, "".join(words), "-".join(words), "".join(full), "-".join(full), " ".join(full)]
    # Some boards are named after the domain, dot included (Mistral AI: jobs.ashbyhq.com/mistral.ai)
    stem = "".join(words)
    out += [f"{stem}.ai", f"{stem}.com", f"{stem}.io"] if "ai" in full else [f"{stem}.com", f"{stem}.ai", f"{stem}.io"]
    if slug and "." not in slug:
        out += [f"{slug}.ai", f"{slug}.com"]
    return [c for i, c in enumerate(out) if c and c not in out[:i]]


def find_board(name: str, slug: str = "", client: httpx.Client | None = None,
               skip: tuple[str, str] | None = None) -> list[tuple[str, str, int]]:
    """Where a company's public job board lives now: [(ats, slug, open_jobs)]. Companies switch ATS (Hebbia moved
    from Ashby to Greenhouse), which shows up as a 404 on the old board."""
    c = client or httpx.Client(headers=UA, timeout=TIMEOUT, follow_redirects=True)
    found = []
    for cand in slug_candidates(name, slug):
        for ats, fetch in FETCHERS.items():
            if (ats, cand) == skip:
                continue
            try:
                jobs = fetch(cand, name, c)
            except (httpx.HTTPError, ValueError, KeyError):
                continue
            if jobs or ats != "lever":          # Lever answers 200 with [] for any name; others 404 when unknown
                found.append((ats, cand, len(jobs)))
        if found:
            break
    return found

# ---- resolving an apply link found on an aggregator back to its ATS ---------
_PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)(?:/jobs/|&token=)(\d+)")),
    ("greenhouse", re.compile(r"greenhouse\.io/.*?[?&]for=([\w-]+).*?[?&]token=(\d+)")),
    ("lever", re.compile(r"jobs(?:\.eu)?\.lever\.co/([\w.-]+)/([0-9a-f-]{36})")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)/([0-9a-f-]{36})")),
]


def resolve_ats_url(url: str) -> tuple[str, str, str] | None:
    """Return (ats, slug, job_id) if the URL points at a supported ATS posting. The slug is the board name as
    the ATS has it (Ashby allows spaces: jobs.ashbyhq.com/hippocratic%20ai -> 'hippocratic ai')."""
    from urllib.parse import unquote
    for ats, rx in _PATTERNS:
        m = rx.search(url or "")
        if m:
            return ats, unquote(m.group(1)), m.group(2)
    return None


def fetch_single(ats: str, slug: str, job_id: str, company: str = "",
                 client: httpx.Client | None = None) -> Job | None:
    """Fetch one canonical posting so aggregator finds get the full, authoritative description."""
    c = client or httpx.Client(headers=UA, timeout=TIMEOUT)
    company = company or slug.replace("-", " ").title()
    try:
        if ats == "greenhouse":
            r = c.get(GREENHOUSE_ONE.format(slug=slug, id=job_id))
            r.raise_for_status()
            j = r.json()
            desc = html_to_text(j.get("content", ""))
            loc = (j.get("location") or {}).get("name", "")
            return Job(source="greenhouse", external_id=f"{slug}/{j['id']}", company=company, title=j["title"],
                       location=loc, remote=_is_remote(loc), url=j["absolute_url"], apply_url=j["absolute_url"],
                       ats="greenhouse", description=desc, salary=_salary_from_text(desc))
        if ats == "lever":
            r = c.get(LEVER_ONE.format(slug=slug, id=job_id), params={"mode": "json"})
            r.raise_for_status()
            # reuse list parser on a one-item payload
            with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[r.json()]))) as mc:
                return fetch_lever(slug, company, mc)[0]
        if ats == "ashby":
            for j in fetch_ashby(slug, company, c):
                if j.external_id.endswith(job_id):
                    return j
    except httpx.HTTPError:
        return None
    return None


_SAL = re.compile(r"\$\s?\d{2,3}(?:,\d{3}|k|K)(?:\s*(?:-|–|to)\s*\$?\s?\d{2,3}(?:,\d{3}|k|K))?(?:\s*(?:USD|per year|/yr|annually))?")


def _salary_from_text(text: str) -> str:
    m = _SAL.search(text or "")
    return m.group(0) if m else ""


# ---------------------------------------------------------------- same job, straight from the employer's board
_TITLE_NOISE = {"remote", "hybrid", "onsite", "us", "usa", "united", "states", "new", "york", "nyc", "sf", "san",
                "francisco", "the", "a", "an", "of", "and", "or", "for", "in", "at", "role", "position"}


def _title_tokens(title: str) -> set[str]:
    t = re.sub(r"\(.*?\)", " ", title.lower())
    return {w for w in re.findall(r"[a-z0-9+#]+", t) if w not in _TITLE_NOISE}


def same_title(a: str, b: str) -> float:
    """1.0 for the same title (ignoring punctuation, location and work-mode words), else word overlap."""
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return 0.0
    return 1.0 if ta == tb else len(ta & tb) / len(ta | tb)


class CompanyBoards:
    """Finds a company's public Greenhouse / Lever / Ashby board once and keeps its openings, so job-site
    listings (TrueUp shows only titles unless you're signed in) can be matched to the real posting."""

    def __init__(self, client: httpx.Client | None = None):
        self.client = client or httpx.Client(headers=UA, timeout=TIMEOUT, follow_redirects=True)
        self.cache: dict[str, tuple[str, str, list[Job]] | None] = {}

    def board(self, company: str, domain: str = "") -> tuple[str, str, list[Job]] | None:
        key = company.lower().strip()
        if key in self.cache:
            return self.cache[key]
        stem = re.sub(r"^www\.", "", (domain or "").lower()).split(".")[0]
        hits = find_board(company, stem, self.client)
        found = None
        if hits:
            ats, slug, _ = max(hits, key=lambda h: h[2])         # the board with openings
            try:
                found = (ats, slug, FETCHERS[ats](slug, company, self.client))
            except httpx.HTTPError:
                found = None
        self.cache[key] = found
        return found

    def match(self, company: str, title: str, domain: str = "", min_score: float = 0.75) -> Job | None:
        b = self.board(company, domain)
        if not b:
            return None
        best = max(b[2], key=lambda j: same_title(title, j.title), default=None)
        return best if best and same_title(title, best.title) >= min_score else None

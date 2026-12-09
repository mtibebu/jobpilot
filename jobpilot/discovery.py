"""Find jobs by role and location, not only at the companies you listed.

`companies` in config.yaml is a starting list. On top of it:
  - Role searches: for each job site you enabled under browser_boards, JobPilot builds search URLs from
    targets.roles and your locations (your first on-site area, plus US remote), in addition to URLs you paste.
  - Followed boards: when any source turns up a relevant job (title fits a target role) on a company's
    Greenhouse, Lever or Ashby board, JobPilot follows that board from then on, so `discover` reads every
    opening there each run through the public APIs. They're kept in data/followed_boards.yaml.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote, quote_plus

import yaml

from .config import Settings
from .db import Tracker

# ---------------------------------------------------------------- does a title fit a target role?
_SYN = [(r"\bml\b", "machine learning"), (r"\bai\b", "artificial intelligence"), (r"\bfde\b", "forward deployed engineer"),
        (r"\bsa\b", "solutions architect"), (r"\bsr\b", "senior")]
# Seniority and other words that don't say what the job is
_MODIFIERS = {"applied", "principal", "senior", "staff", "lead", "head", "chief", "director", "manager", "of",
              "and", "or", "the", "for", "a", "an", "in", "sr", "jr", "i", "ii", "iii", "iv", "founding",
              "engineering", "technical"}
_HEADS = {"architect", "engineer", "lead", "faculty", "professor", "scientist", "researcher", "manager",
          "director", "head", "consultant", "developer", "specialist", "instructor", "lecturer"}
_LEADS = {"lead", "head", "director", "manager"}         # 'ML/AI Engineering Lead' ~ 'Head of AI Engineering'


def _words(text: str) -> list[str]:
    t = text.lower().replace("/", " ")
    for pat, rep in _SYN:
        t = re.sub(pat, rep, t)
    return [w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w   # architects -> architect
            for w in re.findall(r"[a-z0-9+#]+", t)]


def _role_shape(role: str) -> tuple[set[str], set[str]]:
    """(heads, qualifiers): 'ML/AI Engineering Lead' -> ({lead}, {machine, learning, artificial, intelligence})."""
    ws = _words(role)
    heads = {w for w in ws if w in _HEADS} or ({ws[-1]} if ws else set())
    quals = {w for w in ws if w not in _HEADS and w not in _MODIFIERS}
    return heads, quals


def title_fits(title: str, roles: list[str], extra_keywords: list[str] | None = None) -> bool:
    """A title fits a role when it has the role's kind of job (architect, engineer, faculty...) AND at least
    one of what makes it that role (AI, solutions, forward deployed, data science...). Seniority words don't
    count, so 'AI Architect' fits 'Applied AI Architect' but 'Electrical Engineer' doesn't fit
    'Forward Deployed Engineer'. `extra_keywords` (browser.title_keywords) always count as a fit."""
    if not roles and not extra_keywords:
        return True
    low = title.lower()
    if any(k.lower() in low for k in (extra_keywords or [])):
        return True
    tw = set(_words(title))
    if tw & {"intern", "internship", "apprentice"}:
        return False
    for role in roles:
        heads, quals = _role_shape(role)
        if heads & _LEADS:
            heads = heads | _LEADS
        if not tw & (heads | ({"engineer"} if "engineering" in _words(role) else set())):
            continue
        if not quals or tw & quals:
            if quals & {"forward", "deployed"} and not {"forward", "deployed"} <= tw:
                continue                                  # 'deployed' alone isn't an FDE
            return True
    return False


# ---------------------------------------------------------------- searches built from roles and locations
def _city(settings: Settings) -> tuple[str, str] | None:
    """('Washington, DC', 'washington-dc') from the first on-site area."""
    areas = settings.targets.location.onsite_areas
    if not areas:
        return None
    name = areas[0]
    return name, re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


# Wellfound names some places by region rather than city
_WELLFOUND_PLACE = {"washington-dc": "district-of-columbia", "washington-d-c": "district-of-columbia",
                    "new-york-ny": "new-york-city", "new-york": "new-york-city"}


def search_terms(settings: Settings) -> list[str]:
    d = settings.discovery
    terms = d.search_terms or settings.targets.roles
    return [t.replace("/", " ").strip() for t in terms if t.strip()]


def role_search_urls(board: str, settings: Settings) -> list[str]:
    """Search URLs for one job site, one per role x location. Empty for sites without a known search URL."""
    terms = search_terms(settings)
    city = _city(settings)
    remote = settings.targets.location.allow_us_remote
    days = settings.discovery.posted_within_days
    out: list[str] = []
    if not terms:                                # no target roles: nothing to search for
        return out
    if board == "wellfound":                     # its own role names, not your titles: /role/r = remote
        place = _WELLFOUND_PLACE.get(city[1], city[1]) if city else ""
        for r in settings.discovery.wellfound_roles:
            if remote:
                out.append(f"https://wellfound.com/role/r/{r}")
            if place:
                out.append(f"https://wellfound.com/role/l/{r}/{place}")
        return out
    for t in terms:
        if board == "linkedin":
            base = f"https://www.linkedin.com/jobs/search/?keywords={quote(t)}" + (f"&f_TPR=r{days * 86400}" if days else "")
            if city:
                out.append(f"{base}&location={quote(city[0])}&distance=25")
            if remote:
                out.append(f"{base}&location=United%20States&f_WT=2")
        elif board == "indeed":
            base = f"https://www.indeed.com/jobs?q={quote_plus(t)}" + (f"&fromage={days}" if days else "")
            if city:
                out.append(f"{base}&l={quote_plus(city[0])}&radius=25")
            if remote:
                out.append(f"{base}&l=Remote")
        elif board == "lennysjobs":                 # TrueUp searches with a POST: JobPilot types the term and
            places = settings.discovery.trueup_locations or (([city[0]] if city else []) + (["Remote"] if remote else []))
            if not remote:
                places = [p for p in places if p.lower() != "remote"]
            out.append(f"https://www.trueup.io/jobs#q={quote(t)}" + (f"&loc={quote('|'.join(places))}" if places else ""))
        elif board == "builtin":
            if city:
                out.append(f"https://builtin.com/jobs/{city[1]}?search={quote_plus(t)}")
            if remote:
                out.append(f"https://builtin.com/jobs/remote?search={quote_plus(t)}")
    return out


SEARCHABLE = ("linkedin", "indeed", "builtin", "lennysjobs", "wellfound")


def board_urls(settings: Settings) -> dict[str, list[str]]:
    """The URLs each enabled job site is read with: yours from config, then the ones built from your roles."""
    out: dict[str, list[str]] = {}
    d = settings.discovery
    boards = list(settings.browser_boards) + [b for b in d.role_search_boards if b not in settings.browser_boards]
    for board in boards:
        mine = list(settings.browser_boards.get(board) or [])
        built = role_search_urls(board, settings) if (d.role_searches and board in SEARCHABLE
                                                      and board in d.role_search_boards) else []
        if mine or built:
            out[board] = mine + [u for u in built if u not in mine]
    return out


# ---------------------------------------------------------------- followed company boards
def followed_path(settings: Settings) -> Path:
    return settings.data_dir / "followed_boards.yaml"


def load_followed(settings: Settings) -> list[dict]:
    p = followed_path(settings)
    if not p.exists():
        return []
    return [b for b in (yaml.safe_load(p.read_text()) or {}).get("boards", []) if b.get("ats") and b.get("slug")]


def save_followed(settings: Settings, boards: list[dict]) -> None:
    p = followed_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("# Company boards JobPilot follows because a job site led to a relevant role there.\n"
                 "# discover reads all their openings each run. Delete an entry (or set `muted: true`) to stop.\n"
                 + yaml.safe_dump({"boards": boards}, sort_keys=False, allow_unicode=True, width=120))


def follow_found_boards(settings: Settings, tracker: Tracker, log=print) -> list[dict]:
    """Follow every Greenhouse/Lever/Ashby board in the tracker that has a relevant job and isn't followed yet.
    Returns the boards added."""
    from .sources.ats import FETCHERS
    d = settings.discovery
    if not d.follow_found_boards:
        return []
    have = {(c.ats, c.slug.lower()) for c in settings.companies}
    boards = load_followed(settings)
    have |= {(b["ats"], b["slug"].lower()) for b in boards}
    excluded = {c.lower() for c in settings.targets.exclude_companies}
    roles, extra = settings.targets.roles, settings.browser.title_keywords
    added: list[dict] = []
    from .sources.ats import resolve_ats_url
    with tracker._conn() as c:
        rows = c.execute("SELECT ats, external_id, company, title, source, url, apply_url FROM jobs "
                         "WHERE ats IN (?,?,?) ORDER BY discovered_at DESC", tuple(FETCHERS)).fetchall()
    for r in rows:
        if "/" not in r["external_id"] or r["company"].lower() in excluded:
            continue
        # The board name in the job's own link is the current one (Ashby renames: hippocratic-ai -> 'hippocratic ai')
        res = resolve_ats_url(r["url"] or "") or resolve_ats_url(r["apply_url"] or "")
        slug = res[1] if res and res[0] == r["ats"] else r["external_id"].split("/")[0]
        key = (r["ats"], slug.lower())
        if key in have or not title_fits(r["title"], roles, extra):
            continue
        if len([b for b in boards if not b.get("muted")]) >= d.max_followed_boards:
            log(f"  following {d.max_followed_boards} boards already (discovery.max_followed_boards); "
                f"not adding {r['company']}")
            break
        b = {"name": r["company"], "ats": key[0], "slug": slug,
             "found_via": f"{r['title'][:70]} ({r['source'].split('>')[0]})"}
        boards.append(b); added.append(b); have.add(key)
    if added:
        save_followed(settings, boards)
        log("  now following " + ", ".join(f"{b['name']} ({b['ats']}/{b['slug']})" for b in added)
            + f": a job site led to a relevant role there (list: {followed_path(settings)})")
    return added

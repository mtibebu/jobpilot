"""Cross-platform consistency (Dice, 2027 shift 3: social proof).

AI screening can compare your resume against LinkedIn, pinned repos, READMEs, commit history and portfolio.
Mismatched titles, dates or project descriptions undermine an otherwise strong application. This compares
your profile (the source for every resume JobPilot writes) with:
  - files you save in data/public/: a LinkedIn PDF ("More" > "Save to PDF" on your profile), README.md
    files, portfolio pages (.html/.txt/.md/.pdf/.docx)
  - your public GitHub repos, if profile.github is set: names, descriptions, languages, topics, READMEs
and writes data/consistency.md with what to fix and where.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from . import llm
from .config import Settings
from .models import Profile
from .sources.ats import TIMEOUT, UA, html_to_text

GH_API = "https://api.github.com"


class _Mismatch(BaseModel):
    topic: str = Field(description="e.g. 'Acme title', 'claims platform description', 'Python skills'")
    profile_says: str
    source_says: str
    source: str = Field(description="Which file or repo")
    severity: Literal["high", "medium", "low"] = Field(description="high: dates, titles, employers, degrees, "
                                                                   "metrics that differ; medium: scope/role "
                                                                   "descriptions; low: wording, missing detail")
    fix: str = Field(description="Concrete fix and where to make it (profile.yaml, LinkedIn section, README)")


class _Report(BaseModel):
    mismatches: list[_Mismatch] = Field(default_factory=list)
    unverifiable: list[str] = Field(default_factory=list, description=(
        "Notable resume claims with no public trace in any source (e.g. a framework you list but no repo uses), "
        "with a suggestion for how to make it verifiable"))
    consistent: list[str] = Field(default_factory=list, description="Key facts that match everywhere")


SYSTEM = """You check that a candidate's story is consistent across their resume source (PROFILE) and their
public footprint (SOURCES: LinkedIn export, GitHub repos/READMEs, portfolio). AI screeners compare these.
Report concrete mismatches: titles, employers, dates, degrees, project names/scope/metrics, and tech stacks
claimed in one place but contradicted or absent in another. Be specific and quote both sides. Don't invent
facts or judge quality; only consistency and verifiability."""


def read_source(path: Path) -> str:
    suf = path.suffix.lower()
    try:
        if suf == ".pdf":
            from pypdf import PdfReader
            return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)
        if suf == ".docx":
            import docx
            return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
        if suf in (".html", ".htm"):
            return html_to_text(path.read_text(errors="ignore"))
        return path.read_text(errors="ignore")
    except Exception as e:                       # one unreadable file shouldn't stop the check
        return f"[could not read {path.name}: {e}]"


def github_user(profile: Profile) -> str | None:
    g = (profile.github or "").strip()
    m = re.search(r"github\.com/([A-Za-z0-9-]+)", g)
    if m:
        return m.group(1)
    return g if re.fullmatch(r"[A-Za-z0-9-]+", g) else None


def project_repos(profile: Profile) -> list[str]:
    """'owner/repo' for every GitHub link in profile.projects (these can live under an org, not just your user)."""
    out = []
    for p in profile.projects:
        for v in (p.get("url"), p.get("repo")):
            m = re.search(r"github\.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$", str(v or "").strip())
            if m and m.group(1) not in out:
                out.append(m.group(1))
    return out


def _client() -> httpx.Client:
    return httpx.Client(headers={**UA, "Accept": "application/vnd.github+json"}, timeout=TIMEOUT)


def _repo_text(c: httpx.Client, repo: dict) -> tuple[str, str]:
    full = repo["full_name"]
    text = (f"Repo: {full}\nDescription: {repo.get('description') or ''}\n"
            f"Language: {repo.get('language') or ''}\nTopics: {', '.join(repo.get('topics') or [])}\n"
            f"License: {(repo.get('license') or {}).get('spdx_id') or ''}\nLast push: {repo.get('pushed_at', '')}\n")
    rr = c.get(f"{GH_API}/repos/{full}/readme", headers={"Accept": "application/vnd.github.raw"})
    if rr.status_code == 200:
        text += "README:\n" + rr.text[:4000]
    return f"github.com/{full}", text


def fetch_github(user: str | None, client: httpx.Client | None = None, max_repos: int = 8,
                 extra: list[str] | None = None) -> list[tuple[str, str]]:
    """[(label, text)] for the repos named in your projects, then your most recently pushed public, non-fork repos
    (unauthenticated API)."""
    c = client or _client()
    out, seen = [], set()
    for full in extra or []:
        r = c.get(f"{GH_API}/repos/{full}")
        if r.status_code == 200:
            out.append(_repo_text(c, r.json())); seen.add(r.json()["full_name"].lower())
        else:
            out.append((f"github.com/{full}", f"[repo listed in profile.projects but not readable: HTTP {r.status_code}]"))
            seen.add(full.lower())
    if user:
        r = c.get(f"{GH_API}/users/{user}/repos", params={"sort": "pushed", "per_page": 30, "type": "owner"})
        r.raise_for_status()
        repos = [x for x in r.json() if not x.get("fork") and not x.get("archived")
                 and x.get("full_name", f"{user}/{x['name']}").lower() not in seen]
        for repo in repos[:max(0, max_repos - len(out))]:
            repo.setdefault("full_name", f"{user}/{repo['name']}")
            out.append(_repo_text(c, repo))
    return out


def gather(settings: Settings, profile: Profile, use_github: bool = True, log=print) -> list[tuple[str, str]]:
    sources: list[tuple[str, str]] = []
    pub = Path(settings.tailoring.public_dir)
    if pub.exists():
        for f in sorted(pub.iterdir()):
            if f.is_file() and f.suffix.lower() in (".pdf", ".docx", ".html", ".htm", ".md", ".txt"):
                sources.append((f.name, read_source(f)[:15000]))
    user, repos = github_user(profile), project_repos(profile)
    if use_github and (user or repos):
        try:
            sources += fetch_github(user, extra=repos)
        except httpx.HTTPError as e:
            log(f"  GitHub: couldn't read repos ({e}); continuing with saved files")
    return sources


def check(settings: Settings, profile: Profile, use_github: bool = True, log=print) -> Path:
    sources = gather(settings, profile, use_github, log)
    if not sources:
        raise FileNotFoundError(
            f"Nothing to compare yet. Save your LinkedIn profile as PDF (More > Save to PDF) and any portfolio "
            f"pages or README.md files into {settings.tailoring.public_dir}, and/or set github in profile.yaml.")
    log(f"  comparing your profile with {len(sources)} sources: " + ", ".join(s for s, _ in sources[:6])
        + (" ..." if len(sources) > 6 else ""))
    body = "\n\n".join(f"<source name='{name}'>\n{text}\n</source>" for name, text in sources)
    rep = llm.structured(settings.models.tailor, SYSTEM,
                         f"<profile>\n{llm.j(profile.model_dump(exclude={'standard_answers'}))}\n</profile>\n"
                         f"<sources>\n{body}\n</sources>", _Report, max_tokens=6000)
    out = settings.data_dir / "consistency.md"
    out.write_text(render(rep, [s for s, _ in sources]))
    return out


def render(rep: _Report, names: list[str]) -> str:
    L = ["# Consistency check", "", "Sources compared: " + ", ".join(names), ""]
    order = {"high": 0, "medium": 1, "low": 2}
    if rep.mismatches:
        L += ["## Fix these", ""]
        for m in sorted(rep.mismatches, key=lambda x: order[x.severity]):
            L += [f"### [{m.severity}] {m.topic}", f"- Profile: {m.profile_says}",
                  f"- {m.source}: {m.source_says}", f"- Fix: {m.fix}", ""]
    else:
        L += ["No mismatches found.", ""]
    if rep.unverifiable:
        L += ["## Claims with no public trace", ""] + [f"- {u}" for u in rep.unverifiable] + [""]
    if rep.consistent:
        L += ["## Consistent everywhere", ""] + [f"- {c}" for c in rep.consistent] + [""]
    return "\n".join(L)

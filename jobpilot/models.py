from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Status(str, Enum):
    DISCOVERED = "discovered"
    SCREENED_OUT = "screened_out"
    SHORTLISTED = "shortlisted"
    TAILORED = "tailored"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED_BY_ME = "rejected_by_me"
    SUBMITTED = "submitted"
    INTERVIEWING = "interviewing"
    OFFER = "offer"
    DECLINED = "declined"        # employer said no
    WITHDRAWN = "withdrawn"
    CLOSED = "closed"            # the employer took the posting down before you applied
    NOT_PURSUING = "not_pursuing"  # you dropped it (gaps, red flags...); never re-shortlisted automatically
    ARCHIVED = "archived"


# Before you apply, you can drop a job from any of these.
DROPPABLE = {"discovered", "screened_out", "shortlisted", "tailored", "pending_approval", "approved",
             "rejected_by_me", "closed"}

# Allowed transitions. Anything not listed is refused by the tracker.
TRANSITIONS: dict[Status, set[Status]] = {
    Status.DISCOVERED: {Status.SCREENED_OUT, Status.SHORTLISTED, Status.ARCHIVED, Status.CLOSED},
    Status.SCREENED_OUT: {Status.SHORTLISTED, Status.ARCHIVED, Status.CLOSED},
    Status.SHORTLISTED: {Status.TAILORED, Status.ARCHIVED, Status.SCREENED_OUT, Status.CLOSED},
    Status.TAILORED: {Status.PENDING_APPROVAL, Status.TAILORED, Status.ARCHIVED, Status.CLOSED},
    Status.PENDING_APPROVAL: {Status.APPROVED, Status.REJECTED_BY_ME, Status.TAILORED, Status.CLOSED},
    Status.APPROVED: {Status.SUBMITTED, Status.TAILORED, Status.PENDING_APPROVAL, Status.CLOSED},
    Status.REJECTED_BY_ME: {Status.TAILORED, Status.ARCHIVED, Status.CLOSED},
    Status.SUBMITTED: {Status.INTERVIEWING, Status.DECLINED, Status.WITHDRAWN, Status.OFFER},
    Status.INTERVIEWING: {Status.OFFER, Status.DECLINED, Status.WITHDRAWN},
    Status.OFFER: {Status.WITHDRAWN, Status.ARCHIVED},
    Status.DECLINED: {Status.ARCHIVED},
    Status.WITHDRAWN: {Status.ARCHIVED},
    Status.CLOSED: {Status.DISCOVERED, Status.ARCHIVED},   # back to discovered if the posting reappears
    Status.NOT_PURSUING: {Status.SHORTLISTED, Status.ARCHIVED},   # back to the shortlist only via `restore`
    Status.ARCHIVED: set(),
}
for _s in DROPPABLE:
    TRANSITIONS[Status(_s)].add(Status.NOT_PURSUING)


def role_signature(company: str, title: str) -> tuple[str, str]:
    """Company + title with punctuation, location and work-mode words removed, so a reposted requisition
    ("Resident Solutions Architect - Remote, US") matches the one you dropped."""
    import re
    t = re.sub(r"\(.*?\)", " ", title.lower())
    t = re.sub(r"[^a-z0-9+#]+", " ", t)
    noise = {"remote", "hybrid", "onsite", "on", "site", "us", "usa", "united", "states", "washington", "dc", "va",
             "virginia", "new", "york", "nyc", "sf", "san", "francisco", "seattle", "east", "west", "coast",
             "north", "america", "amer", "na", "emea", "apac"}
    words = [w for w in t.split() if w not in noise]
    return re.sub(r"[^a-z0-9]+", " ", company.lower()).strip(), " ".join(words)


class Job(BaseModel):
    source: str                      # greenhouse | lever | ashby | hiringcafe | lennysjobs | linkedin | indeed | manual
    external_id: str
    company: str
    title: str
    location: str = ""
    remote: bool | None = None
    url: str                         # posting page
    apply_url: str = ""              # ATS form if known
    ats: str | None = None           # greenhouse | lever | ashby | None
    description: str = ""
    salary: str = ""
    posted_at: str = ""
    discovered_at: str = Field(default_factory=now)

    @property
    def key(self) -> str:
        return f"{self.source}:{self.external_id}"


class Profile(BaseModel):
    name: str
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""
    github: str = ""
    website: str = ""
    headline: str = ""
    summary: str = ""
    skills: list[str] = Field(default_factory=list)
    experience: list[dict] = Field(default_factory=list)    # {title, company, start, end, bullets: []}
    education: list[dict] = Field(default_factory=list)
    publications: list[str] = Field(default_factory=list)
    # {name, url, package, description, highlights: [], tech: [], verification}; public projects screeners can check
    projects: list[dict] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    work_authorization: str = ""      # answer used for "authorized to work" questions; you fill this in
    needs_sponsorship: bool | None = None
    standard_answers: dict[str, str] = Field(default_factory=dict)   # reusable answers to common form questions


class MatchResult(BaseModel):
    score: int                        # 0-100
    matched_skills: list[str]
    missing_skills: list[str]
    seniority_fit: str
    rationale: str
    red_flags: list[str] = Field(default_factory=list)
    # employer classification, inferred by Claude from the posting
    company_type: str = "unknown"        # ai_lab | ai_startup | big_tech | enterprise | consulting | academia | government | other | unknown
    industry: str = "unknown"            # finance | healthcare | high_tech | public_sector | education | other | unknown
    base_max_usd: int | None = None      # top of posted base range, None if not posted
    equity: str = "unknown"              # rsus | options | none_mentioned | unknown
    location_fit: str = Field("unknown", description=(
        "eligible | ineligible | unclear: can the candidate do this job from where they are, per "
        "<candidate_location>"))
    location_note: str = Field("", description="Short evidence for location_fit, e.g. 'hybrid 3 days in NYC'")
    clearance: str = Field("unknown", description=(
        "none | preferred | obtainable | active. 'active' ONLY when the candidate must already hold a security "
        "clearance to be considered; 'obtainable' when eligibility/willingness to obtain one is enough; "
        "'preferred' when it's a plus; 'none' when the posting doesn't ask for one"))
    clearance_level: str = Field("", description="Level named for that requirement, e.g. 'TS/SCI', 'Top Secret', "
                                                 "'Secret', 'Public Trust'; '' if none")
    final_rank: float | None = None      # score + preference adjustments
    preference_notes: list[str] = Field(default_factory=list)


class TailoredPacket(BaseModel):
    """Everything that would be sent to an employer. The approval hash covers all of it."""
    resume_markdown: str
    cover_letter: str
    form_answers: dict[str, str] = Field(default_factory=dict)
    unsupported_claims: list[str] = Field(default_factory=list)   # from the fact-check pass; must be empty to approve
    # Exact plan for the employer's form, filled by `prepare`: [{label, selector, kind, value, required}]
    field_plan: list[dict] = Field(default_factory=list)
    # Review aids. Not sent to the employer, so not part of the approval hash:
    #   evidence_map: job requirement -> your evidence (project, outcome, how it can be verified)
    #   warnings: non-blocking quality findings (format, top-third coverage, unbacked skills, AI phrasing)
    #   profile_suggestions: facts worth adding to profile.yaml if they're true (e.g. a missing metric)
    #   ats_report: the ATS match score, its breakdown and what would raise it (see jobpilot/ats_score.py)
    evidence_map: list[dict] = Field(default_factory=list)
    ats_report: dict = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    profile_suggestions: list[str] = Field(default_factory=list)

    def blockers(self) -> list[str]:
        out = [f"unsupported claim: {c}" for c in self.unsupported_claims]
        for f in self.field_plan:
            if f.get("value") == NEEDS_INPUT:
                out.append(f"needs your answer: {f.get('label')}")
        return out

    def content_hash(self, resume_file_bytes: bytes = b"") -> str:
        payload = json.dumps({
            "resume": self.resume_markdown, "cover": self.cover_letter,
            "answers": self.form_answers, "plan": self.field_plan,
        }, sort_keys=True, ensure_ascii=False).encode()
        return hashlib.sha256(payload + b"\x00" + resume_file_bytes).hexdigest()


NEEDS_INPUT = "__NEEDS_YOUR_INPUT__"

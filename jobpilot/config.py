from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from .location import DEFAULT_ONSITE_AREAS


class Models(BaseModel):
    screen: str = "claude-haiku-5-5"
    score: str = "claude-sonnet-5-5"
    tailor: str = "claude-opus-5-5"
    agent: str = "claude-sonnet-5-5"


class LLM(BaseModel):
    """Which route model calls take.

    api:         Anthropic Messages API with ANTHROPIC_API_KEY (Console billing).
    claude_code: the local Claude Code CLI (`claude -p`), signed in with your own Pro/Max subscription
                 (`claude` then /login, or CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`).
                 Personal use only: don't share JobPilot configured this way with other people.
    """
    backend: Literal["api", "claude_code"] = "api"
    claude_path: str = "claude"            # path to the Claude Code CLI
    timeout_s: int = 600                   # per call
    concurrency: int = 4                   # parallel scoring calls; keep low on a subscription
    ignore_api_key: bool = True            # claude_code: drop ANTHROPIC_API_KEY so your subscription is used
    # The user agreed that model calls may send their resume/profile and job postings to this backend.
    # Off until they say yes (`jobpilot setup --allow-model-calls`); every model call checks it.
    data_consent: bool = False


class Preferences(BaseModel):
    """Soft preferences: they raise ranking, they don't filter (except exclude_company_types)."""
    # ai_lab, ai_startup, big_tech, enterprise, consulting, academia, government, other
    preferred_company_types: list[str] = Field(default_factory=list)
    exclude_company_types: list[str] = Field(default_factory=list)          # hard exclusion, e.g. ["consulting"]
    # finance, healthcare, high_tech, public_sector, education, other
    preferred_industries: list[str] = Field(default_factory=list)
    preferred_min_base_usd: int = 0                                         # 0 = no pay preference
    prefer_rsus: bool = False
    # points added to the 0-100 skill score for the final rank
    weights: dict[str, int] = Field(default_factory=lambda: {
        "company_type": 8, "industry": 5, "base_pay": 6, "rsus": 4, "unknown_pay": 0,
    })


class LocationPolicy(BaseModel):
    """Where you can work. Jobs that can't be done from here are dropped before any Claude call when the
    listed location settles it, and after scoring when the posting text does."""
    enforce: bool = True
    onsite_areas: list[str] = Field(default_factory=lambda: list(DEFAULT_ONSITE_AREAS))  # on-site/hybrid OK here
    allow_us_remote: bool = True        # fully remote anywhere in the US
    home_states: list[str] = Field(default_factory=list)   # remote limited to these states is OK too; empty =
                                                           # the states of onsite_areas ("Austin, TX" -> TX)
    keep_unclear: bool = True           # keep (flagged) jobs whose location even Claude can't pin down


class ClearancePolicy(BaseModel):
    """Security clearance you hold. Roles that require an active clearance above it are dropped; roles that
    only require eligibility to obtain one are kept and flagged."""
    held: Literal["none", "public_trust", "secret", "top_secret", "ts_sci"] = "none"
    enforce: bool = True


class Targets(BaseModel):
    roles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)      # older setting: merged into location.onsite_areas
    location: LocationPolicy = Field(default_factory=LocationPolicy)
    clearance: ClearancePolicy = Field(default_factory=ClearancePolicy)
    exclude_companies: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    preferences: Preferences = Field(default_factory=Preferences)

    @model_validator(mode="after")
    def _merge_locations(self):
        have = {a.lower() for a in self.location.onsite_areas}
        for loc in self.locations:
            if loc.strip() and "remote" not in loc.lower() and loc.lower() not in have:
                self.location.onsite_areas.append(loc); have.add(loc.lower())
        return self


class Matching(BaseModel):
    prefilter_min: float = 0.15
    shortlist_min: int = 70


class Company(BaseModel):
    name: str
    ats: Literal["greenhouse", "lever", "ashby"]
    slug: str


class Submission(BaseModel):
    mode: Literal["fill_and_pause", "approve_then_click"] = "fill_and_pause"
    headless: bool = False
    slow_mo_ms: int = 250


class Browser(BaseModel):
    """Browser JobPilot drives for the browser boards and the application forms."""
    channel: str | None = None            # e.g. "chrome" to use your installed Chrome instead of Playwright's Chromium
    executable_path: str | None = None    # or an explicit browser binary
    extra_link_patterns: dict[str, list[str]] = Field(default_factory=dict)   # board -> regexes for job links
    # Listings are kept when their title shares a word with your target roles (or matches these).
    title_keywords: list[str] = Field(default_factory=list)
    args: list[str] = Field(default_factory=list)   # extra browser flags
    max_scroll_rounds: int = 10
    challenge_wait_s: int = 120           # how long to wait for you to clear a verification check or sign in

    def launch_kwargs(self) -> dict:
        kw: dict = {"args": list(self.args)} if self.args else {}
        if self.channel:
            kw["channel"] = self.channel
        if self.executable_path:
            kw["executable_path"] = self.executable_path
        return kw


class Tailoring(BaseModel):
    """How applications are written and checked (see README: Tailoring)."""
    auto_revise_style: bool = True        # one extra Claude pass when the AI-phrasing lint finds hits
    auto_fix_claims: bool = True          # one repair round for fact-check findings, then a re-check
    max_summary_words: int = 60           # the summary is read in the first ~6-second scan
    # ATS match score (see README: ATS score). Tailoring revises the resume until it reaches the band, using
    # only what your profile supports; skills you don't have are never added, so some jobs cap below it.
    ats_optimize: bool = True
    ats_target_low: int = 90
    ats_target_high: int = 95
    ats_max_rounds: int = 2               # extra Claude passes at most
    extra_ai_phrases: list[str] = Field(default_factory=list)   # your own phrases to flag
    public_dir: Path = Path("./data/public")   # LinkedIn PDF export, READMEs, portfolio pages for `consistency`


class ResumeVariant(BaseModel):
    """A base resume with its own emphasis. Tailoring starts from the variant whose keywords best match."""
    name: str
    path: Path
    keywords: list[str] = Field(default_factory=list)   # matched against the job title (case-insensitive)


class Discovery(BaseModel):
    """How far discovery reaches beyond your `companies` list (see README: Finding jobs)."""
    role_searches: bool = True                 # build search URLs for job sites from your roles and locations
    # which job sites get those searches (builtin, linkedin, lennysjobs = TrueUp, indeed)
    role_search_boards: list[str] = Field(default_factory=lambda: ["builtin", "linkedin", "lennysjobs", "wellfound"])
    # TrueUp's Location filter options to pick; empty = your first on-site area + "Remote"
    trueup_locations: list[str] = Field(default_factory=list)   # empty = first on-site area + "Remote"
    # Wellfound only has pages for its own role names (wellfound.com/role/r/<name>), not free-text titles
    wellfound_roles: list[str] = Field(default_factory=lambda: [
        "solutions-architect", "artificial-intelligence-engineer", "machine-learning-engineer"])
    search_terms: list[str] = Field(default_factory=list)   # what to search for; empty = targets.roles
    posted_within_days: int = 14               # LinkedIn / Indeed searches: only recent postings (0 = any)
    # don't store postings whose listed location is clearly outside targets.location (unclear ones are kept)
    skip_out_of_area: bool = True
    follow_found_boards: bool = True           # follow a company's ATS board once a relevant job turns up there
    max_followed_boards: int = 300


class Interview(BaseModel):
    """Interview prep hand-off (see README: Interview prep)."""
    # Your technical-learning-lab clone (github.com/mtibebu/technical-learning-lab): `jobpilot prep-kit` writes
    # each job's prep kit to topics/interview-prep/ there, so its mock-interview skill practises with it.
    lab_dir: Path | None = None


class Settings(BaseModel):
    data_dir: Path = Path("./data")
    resume_variants: list[ResumeVariant] = Field(default_factory=list)
    profile_path: Path = Path("./data/profile.yaml")
    llm: LLM = Field(default_factory=LLM)
    tailoring: Tailoring = Field(default_factory=Tailoring)
    models: Models = Field(default_factory=Models)
    targets: Targets = Field(default_factory=Targets)
    matching: Matching = Field(default_factory=Matching)
    companies: list[Company] = Field(default_factory=list)
    browser_boards: dict[str, list[str]] = Field(default_factory=dict)
    discovery: Discovery = Field(default_factory=Discovery)
    interview: Interview = Field(default_factory=Interview)
    browser: Browser = Field(default_factory=Browser)
    submission: Submission = Field(default_factory=Submission)

    @property
    def stories_path(self) -> Path:
        return self.data_dir / "stories.yaml"

    @property
    def debug_dir(self) -> Path:
        return self.data_dir / "debug"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jobpilot.db"

    @property
    def docs_dir(self) -> Path:
        return self.data_dir / "applications"

    @property
    def browser_profile_dir(self) -> Path:
        return self.data_dir / "browser-profile"


def load_settings(path: str | Path = "config.yaml") -> Settings:
    p = Path(path)
    raw = yaml.safe_load(p.read_text()) if p.exists() else {}
    s = Settings.model_validate(raw or {})
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.docs_dir.mkdir(parents=True, exist_ok=True)
    from . import llm
    llm.configure(s.llm)
    return s

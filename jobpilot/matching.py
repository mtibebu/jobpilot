"""Two-stage skill matching plus your company/comp preferences.

Stage 1 (free): keyword overlap between your profile skills and the posting, plus hard exclusions.
Stage 2 (Claude): skill-fit score with reasons, and employer classification (type, industry, pay, equity).
Then: consulting and location -> hard exclusion; preferences -> rank adjustment (never a filter).

Location: the listed location is checked for free first (jobpilot.location). Only jobs it can't settle go
to Claude with the posting, and Claude's location_fit decides. Already-shortlisted jobs are rechecked
against the current rules at the start of every run.
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import llm
from .config import Preferences, Settings
from .db import Tracker
from .llm import UsageLimitError
from .clearance import LEVEL_NAMES, clearance_requirement, level_of, satisfies
from .clearance import describe as describe_clearance
from .location import describe_policy, location_verdict
from .models import Job, MatchResult, Profile, Status, role_signature

_WORD = re.compile(r"[a-z0-9][a-z0-9+#./-]*")

# Common names for consulting/services firms, used as a cheap pre-LLM guard.
CONSULTING_HINTS = re.compile(
    r"\b(consulting|consultancy|advisory services|professional services firm|deloitte|accenture|kpmg|"
    r"pwc|pricewaterhouse|ernst\s*&\s*young|\bey\b|mckinsey|boston consulting|bain\s*&|booz allen|"
    r"capgemini|cognizant|infosys|wipro|tata consultancy|slalom|thoughtworks|epam|globant|"
    r"guidehouse|north highland|west monroe|avanade|publicis sapient)\b", re.I)


def _norm(s: str) -> set[str]:
    return {w.rstrip("./-") for w in _WORD.findall(s.lower())} - {""}


def hard_exclusion(job: Job, settings: Settings) -> str | None:
    """Rules that rule a job out regardless of fit. Returns the reason, or None."""
    t = settings.targets
    if job.company.strip().lower() in {c.strip().lower() for c in t.exclude_companies}:
        return f"excluded company: {job.company}"
    text = f"{job.title}\n{job.description}".lower()
    for kw in t.exclude_keywords:
        if kw.lower() in text:
            return f"excluded keyword: {kw}"
    if "consulting" in t.preferences.exclude_company_types and CONSULTING_HINTS.search(job.company):
        return "consulting firm"
    if t.location.enforce:
        v, why = location_verdict(job.location, job.remote, t.location.onsite_areas, t.location.allow_us_remote,
                                  job.description, t.location.home_states)
        if v == "no":
            return f"location: {why}"
    if t.clearance.enforce:
        kind, level, evidence = clearance_requirement(job.description)
        if kind == "active" and not satisfies(t.clearance.held, level):
            return f"clearance: requires an active {LEVEL_NAMES.get(level, level)} clearance (\"{evidence[:80]}\")"
    return None


def clearance_blocks(res: MatchResult, settings: Settings) -> str | None:
    """Claude's reading of the clearance requirement, applied to your clearance."""
    pol = settings.targets.clearance
    if pol.enforce and res.clearance == "active" and not satisfies(pol.held, level_of(res.clearance_level or "")):
        return f"clearance: requires an active {res.clearance_level or 'security'} clearance"
    return None


def prefilter(job: Job, profile: Profile, settings: Settings) -> tuple[float, str | None]:
    """Return (overlap 0-1, reason-if-excluded)."""
    reason = hard_exclusion(job, settings)
    if reason:
        return 0.0, reason
    text = f"{job.title}\n{job.description}".lower()
    words = _norm(text)
    skills = [s for s in profile.skills if s.strip()]
    if not skills:
        return 1.0, None
    hits = sum(1 for s in skills if _norm(s) and _norm(s) <= words)
    overlap = hits / len(skills)
    title_hit = any(_norm(r) & _norm(job.title) for r in settings.targets.roles)
    return min(1.0, overlap + (0.15 if title_hit else 0.0)), None


SCORE_SYSTEM = """You are a rigorous technical recruiter scoring how well a candidate fits a job.
Score 0-100 on skills and seniority fit only, using this anchor:
90+ = meets nearly every requirement at the right level; 70-89 = strong, minor gaps; 50-69 = plausible
stretch; <50 = poor fit. Be skeptical: don't credit skills the profile doesn't show.

Also classify the EMPLOYER from the posting text (and general knowledge of well-known companies):
- company_type: ai_lab (frontier model developer), ai_startup (venture-backed company whose core product is AI),
  big_tech, enterprise, consulting (consulting / professional services / systems integrator / staffing),
  academia, government, other, unknown
- industry: finance, healthcare, high_tech, public_sector, education, other, unknown
- base_max_usd: top of the posted BASE salary range in USD/year, or null if not posted
- equity: rsus, options, none_mentioned, unknown
Use 'unknown' rather than guessing.

Finally judge LOCATION against <candidate_location>, using the job's location and the posting text:
- location_fit = eligible: the candidate can do this job from where they are (on-site/hybrid in their area,
  or remote from anywhere in the US, or remote scoped to the candidate's own state).
  If the job offers several offices, one of them being in a listed area is enough. Judge by the listed
  areas, not by the home address in the profile.
- ineligible: every option requires on-site or hybrid work outside the listed areas, or remote work only from
  outside the US or from specific other states.
- unclear: the posting doesn't say enough.
- location_note: the deciding evidence in a few words (e.g. "hybrid 3 days/week in NYC", "remote, US").
Location doesn't affect the score.

And SECURITY CLEARANCE, using <candidate_clearance>:
- clearance = active only if the candidate must ALREADY hold a clearance to be considered ("Active TS/SCI
  clearance", "must hold", a clearance listed under required qualifications).
- obtainable if eligibility or willingness to obtain one is enough ("or eligibility to obtain one").
- preferred if it's a plus or nice to have; none if the posting doesn't ask for one.
- clearance_level: the level named ("TS/SCI", "Top Secret", "Secret"), or "".
Clearance doesn't affect the score."""


def score_job(job: Job, profile: Profile, settings: Settings) -> MatchResult:
    user = (f"<candidate>\n{llm.j(profile.model_dump(exclude={'standard_answers', 'phone', 'email'}))}\n</candidate>\n"
            f"<target_roles>{', '.join(settings.targets.roles)}</target_roles>\n"
            f"<candidate_location>{describe_policy(settings.targets.location.onsite_areas, settings.targets.location.allow_us_remote, settings.targets.location.home_states)}</candidate_location>\n"
            f"<candidate_clearance>{describe_clearance(settings.targets.clearance.held)}</candidate_clearance>\n"
            f"<job company='{job.company}' title='{job.title}' location='{job.location}' salary='{job.salary}'>\n"
            f"{job.description[:15000]}\n</job>")
    res = llm.structured(settings.models.score, SCORE_SYSTEM, user, MatchResult, max_tokens=2000)
    return apply_preferences(res, settings.targets.preferences)


def apply_preferences(r: MatchResult, p: Preferences) -> MatchResult:
    w = p.weights
    bonus, notes = 0.0, []
    if r.company_type in p.preferred_company_types:
        bonus += w.get("company_type", 0); notes.append(f"+{w.get('company_type', 0)} {r.company_type}")
    if r.industry in p.preferred_industries:
        bonus += w.get("industry", 0); notes.append(f"+{w.get('industry', 0)} {r.industry}")
    if r.base_max_usd is not None:
        if r.base_max_usd >= p.preferred_min_base_usd:
            bonus += w.get("base_pay", 0); notes.append(f"+{w.get('base_pay', 0)} base up to ${r.base_max_usd:,}")
        else:
            bonus -= w.get("base_pay", 0); notes.append(f"-{w.get('base_pay', 0)} base tops at ${r.base_max_usd:,}")
    else:
        bonus += w.get("unknown_pay", 0); notes.append("pay not posted")
    if p.prefer_rsus and r.equity == "rsus":
        bonus += w.get("rsus", 0); notes.append(f"+{w.get('rsus', 0)} RSUs")
    r.final_rank = round(r.score + bonus, 1)
    r.preference_notes = notes
    return r


_SKIPPED = object()     # job not attempted because the usage limit was already hit


def location_blocks(res: MatchResult, job: Job, settings: Settings) -> str | None:
    """Claude's reading of the location, applied to your rules. If the job's listed location names one of your
    areas, an "ineligible" reading contradicts the listing: keep the job and flag it instead of hiding it."""
    pol = settings.targets.location
    if not pol.enforce:
        return None
    if res.location_fit == "ineligible":
        v, why = location_verdict(job.location, job.remote, pol.onsite_areas, pol.allow_us_remote)
        if v == "ok" and why.startswith("in your area"):
            flag = f"Check location: {res.location_note or job.location}"
            if flag not in res.red_flags:
                res.red_flags.append(flag)
            return None
        return f"location: {res.location_note or job.location or 'not in your area'}"
    if res.location_fit == "unclear" and not pol.keep_unclear:
        return f"location: unclear: {res.location_note or job.location or 'not stated'}"
    return None


def recheck_tracked(settings: Settings, tracker: Tracker, log=print) -> int:
    """Apply the current exclusion, location and clearance rules to jobs scored earlier. Shortlisted jobs that no longer
    qualify are screened out; ones further along (tailored, awaiting approval, approved) are only reported,
    since you may have work in them."""

    def reason_for(key):
        job, _ = tracker.get_job(key)
        r = hard_exclusion(job, settings)          # free rules, applied to the posting text
        m = None if r else tracker.get_match(key)  # then what Claude concluded when it scored the job
        if m:
            r = clearance_blocks(m, settings) or location_blocks(m, job, settings)
        return job, r

    removed = []
    for row in tracker.list_jobs([Status.SHORTLISTED], limit=100000):
        job, r = reason_for(row["key"])
        if r:
            tracker.set_status(job.key, Status.SCREENED_OUT, f"{r} (rechecked)")
            removed.append((job, r))
    later = []
    for row in tracker.list_jobs([Status.TAILORED, Status.PENDING_APPROVAL, Status.APPROVED], limit=100000):
        job, r = reason_for(row["key"])
        if r:
            later.append((job, r))
    if removed:
        log(f"  removed {len(removed)} shortlisted jobs that don't fit your rules:")
        for job, r in removed[:15]:
            log(f"    - {job.company[:22]} — {job.title[:48]}: {r}")
        if len(removed) > 15:
            log(f"    ... and {len(removed) - 15} more (jobpilot list --status screened_out)")
    for job, r in later:
        log(f"  ! {job.company} — {job.title} is in progress but doesn't fit ({r}). "
            f"Archive or reject it if you won't apply: jobpilot show '{job.key}'")
    return len(removed)


def run_matching(settings: Settings, tracker: Tracker, profile: Profile, limit: int = 200,
                 workers: int | None = None, log=print) -> dict[str, int]:
    """`limit` caps how many jobs go to Claude this run. The free checks (exclusions, location, keyword
    overlap) always run over every unscored job, so what's left afterwards really needs Claude."""
    workers = workers or settings.llm.concurrency
    counts = {"screened_out": 0, "shortlisted": 0, "scored": 0}
    counts["rechecked_out"] = recheck_tracked(settings, tracker, log)
    jobs = tracker.list_jobs([Status.DISCOVERED], limit=1_000_000)
    dropped = tracker.dropped_roles()
    to_score: list[tuple[Job, float]] = []
    for row in jobs:
        job, _ = tracker.get_job(row["key"])
        prev = dropped.get(role_signature(job.company, job.title))
        if prev:                                # a repost of a role you already said no to
            tracker.save_match(job.key, 0.0, None)
            tracker.set_status(job.key, Status.SCREENED_OUT,
                               f"same role as {prev[0]}, which you're not pursuing" + (f": {prev[1]}" if prev[1] else ""))
            counts["screened_out"] += 1
            counts["repost_out"] = counts.get("repost_out", 0) + 1
            continue
        overlap, reason = prefilter(job, profile, settings)
        if reason or overlap < settings.matching.prefilter_min:
            tracker.save_match(job.key, overlap, None)
            tracker.set_status(job.key, Status.SCREENED_OUT, reason or f"overlap {overlap:.2f}")
            counts["screened_out"] += 1
            if reason and reason.startswith("location:"):
                counts["location_out"] = counts.get("location_out", 0) + 1
        else:
            to_score.append((job, overlap))

    log(f"  prefilter: {counts['screened_out']} of {len(jobs)} unscored jobs dropped without Claude"
        + (f" ({counts['location_out']} for location)" if counts.get("location_out") else "")
        + (f" ({counts['repost_out']} reposts of roles you dropped)" if counts.get("repost_out") else "")
        + f"; {len(to_score)} need Claude" + (f", scoring {min(limit, len(to_score))} this run" if limit < len(to_score) else ""))
    to_score = to_score[:max(0, limit)]
    if to_score:
        from . import llm
        llm.check_consent()             # before any job text is sent to the model backend
    excluded_types = set(settings.targets.preferences.exclude_company_types)

    stop = threading.Event()        # set by a worker the moment any call hits the usage limit

    def work(item):
        job, overlap = item
        if stop.is_set():
            return job, overlap, None, _SKIPPED
        try:
            return job, overlap, score_job(job, profile, settings), None
        except UsageLimitError as e:
            stop.set()
            return job, overlap, None, e
        except Exception as e:
            return job, overlap, None, e

    pol = settings.targets.location

    def _record(job, overlap, res) -> str:
        counts["scored"] += 1
        if pol.enforce and res.location_fit == "unclear":
            res.red_flags.append(f"Location unclear: {res.location_note or job.location or 'not stated'}")
        if settings.targets.clearance.enforce and res.clearance == "obtainable":
            res.red_flags.append(f"Requires eligibility to obtain a {res.clearance_level or 'security'} clearance")
        off_area = location_blocks(res, job, settings)      # may add a flag, so before saving
        tracker.save_match(job.key, overlap, res, settings.models.score)
        blocked = clearance_blocks(res, settings)
        if blocked:
            tracker.set_status(job.key, Status.SCREENED_OUT, blocked)
            counts["screened_out"] += 1
            return blocked
        if off_area:
            tracker.set_status(job.key, Status.SCREENED_OUT, off_area)
            counts["screened_out"] += 1
            return f"outside your locations ({off_area.removeprefix('location: ')[:50]})"
        if res.company_type in excluded_types:
            tracker.set_status(job.key, Status.SCREENED_OUT, f"excluded company type: {res.company_type}")
            counts["screened_out"] += 1
            return f"excluded ({res.company_type})"
        if res.score >= settings.matching.shortlist_min:
            tracker.set_status(job.key, Status.SHORTLISTED,
                               f"score {res.score}, rank {res.final_rank} ({'; '.join(res.preference_notes)})")
            counts["shortlisted"] += 1
            return f"SHORTLISTED, rank {res.final_rank}"
        tracker.set_status(job.key, Status.SCREENED_OUT, f"score {res.score}")
        counts["screened_out"] += 1
        return "below shortlist"

    total = len(to_score)
    if total:
        log(f"  scoring {total} jobs with {settings.models.score} via {settings.llm.backend} "
            f"({workers} at a time); each takes roughly 10-40s")
    t0 = time.time()
    done = 0
    limit_hit: UsageLimitError | None = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, item) for item in to_score]
        for fut in as_completed(futures):           # report each job as it finishes, not in input order
            if fut.cancelled():
                continue
            job, overlap, res, err = fut.result()
            if err is _SKIPPED:
                continue
            if limit_hit:                            # calls already in flight when the limit hit
                if not err:
                    _record(job, overlap, res)
                continue
            done += 1
            label = f"  [{done}/{total}] {job.company[:24]} — {job.title[:50]}"
            if isinstance(err, UsageLimitError):
                limit_hit = err
                for f in futures:                    # don't start the rest: they'd all fail the same way
                    f.cancel()
                log(f"{label}: usage limit reached"
                    + (f" (resets {err.reset_hint})" if err.reset_hint else ""))
                continue
            if err:
                log(f"{label}: failed: {str(err)[:160]}")
                continue
            outcome = _record(job, overlap, res)
            eta = (time.time() - t0) / done * (total - done)
            log(f"{label}: score {res.score}, {outcome}" + (f"  (~{eta / 60:.0f} min left)" if done < total else ""))

    counts["remaining"] = len(tracker.list_jobs([Status.DISCOVERED], limit=100000))
    if limit_hit:
        counts["stopped_for_limit"] = 1
        log(f"  Stopped at the usage limit. Everything scored so far is saved; {counts['remaining']} jobs "
            f"still to score. Run `jobpilot match` again"
            + (f" after it resets ({limit_hit.reset_hint})." if limit_hit.reset_hint else " after it resets.")
            + " A scheduled run (`jobpilot schedule install`) does this for you.")
    return counts

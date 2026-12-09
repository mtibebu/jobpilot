"""Tailored resume, cover letter and form answers, built from an evidence map and fact-checked.

Four steps, shaped by how screening is changing in 2027 (Dice: semantic AI screening, authenticity checks,
evidence maps, simple formats, the 6-second F-pattern scan):

1. Evidence map. The job's top requirements, each mapped to the candidate's evidence: which project,
   what they did, the outcome, and how an employer could verify it. Gaps are named, never papered over.
2. Draft. Resume, cover letter and answers written from the map: the strongest proof in the top third,
   CAR-style bullets with outcomes, only demonstrable skills, the same project names and numbers everywhere,
   and a plain single-column format parsers read reliably.
3. Style pass (only if the AI-phrasing lint finds stock phrases): rewrite just those sentences.
4. Fact-check, by a separate call that sees only the profile and the draft: invented or inflated claims
   block approval; skills nothing on the page demonstrates are warned about.

Tailoring may reorder, select, emphasize and rephrase. It may not invent.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from . import ats_score, llm, quality
from .config import Settings
from .db import Tracker
from .models import Job, Profile, Status, TailoredPacket


class PostingClosed(ValueError):
    pass


# ---------------------------------------------------------------- schemas
class _Evidence(BaseModel):
    source: str = Field(description="Where it comes from: role + project, publication, certification, or degree, "
                                    "e.g. 'Acme: claims triage assistant'")
    action: str = Field(description="What the candidate did, from the profile (near-verbatim)")
    outcome: str = Field(default="", description="The result or metric exactly as the profile states it; '' if "
                                                 "the profile states none. Never estimate.")
    verification: str = Field(default="", description="How an employer could check it: e.g. 'released to "
                              "production', 'ACM DL doi.org/...', 'AWS certification', 'GitHub repo', 'reference "
                              "from the client'. '' if nothing in the profile supports verification.")


class _Requirement(BaseModel):
    requirement: str = Field(description="One requirement from the posting, in a few words")
    priority: Literal["must", "nice"]
    keywords: list[str] = Field(description="2-4 words/phrases a reader would look for, as the posting says them")
    evidence: list[_Evidence] = Field(default_factory=list, description="Best 1-2 pieces of evidence, strongest first")
    status: Literal["covered", "partial", "gap"]


class _EvidenceMap(BaseModel):
    requirements: list[_Requirement] = Field(description="6-10 requirements, most important first")
    profile_suggestions: list[str] = Field(default_factory=list, description=(
        "Up to 5 specific facts the candidate could add to their profile IF TRUE that would strengthen this "
        "application, e.g. 'Claims assistant: add a measurable outcome (users, latency, cost) if you can verify "
        "it'. Phrase as prompts, never as claims."))


class _Draft(BaseModel):
    resume_markdown: str = Field(description="Full one-to-two page resume in Markdown")
    cover_letter: str = Field(description="Cover letter, 250-320 words, plain text")
    form_answers: dict[str, str] = Field(
        default_factory=dict,
        description="Short answers for likely application questions, e.g. 'Why this company?', "
                    "'Why this role?'. 60-120 words each.")


class _Revision(BaseModel):
    resume_markdown: str
    cover_letter: str
    form_answers: dict[str, str] = Field(default_factory=dict)


class _Check(BaseModel):
    unsupported_claims: list[str] = Field(
        description="Each statement in the draft that the profile does not support (invented metrics, "
                    "employers, titles, dates, degrees, skills, tools, or inflated scope). Empty if none.")
    inflated_metrics: list[str] = Field(default_factory=list, description=(
        "Numbers that differ from the profile: rounded up, given a '+', changed units, or attached to a "
        "different project. Empty if none."))
    unbacked_skills: list[str] = Field(default_factory=list, description=(
        "Skills or tools the draft lists that no experience bullet, project, publication, certification or "
        "degree in the DRAFT shows being used. Empty if none."))
    top_third_missing: list[str] = Field(default_factory=list, description=(
        "Which of <top_requirements> a recruiter could NOT tell the candidate meets from the resume's top third "
        "alone (name, headline, summary, first two bullets of the first role). Judge meaning, not exact words. "
        "Empty if all are clear."))


# ---------------------------------------------------------------- prompts
MAP_SYSTEM = """You build an evidence map for one job application.
From <job>, pick the 6-10 requirements that will decide screening, most important first; mark each must or nice.
For each, find the candidate's best evidence in <profile>: the source (role/project, publication, certification,
degree), what they did, the outcome, and how an employer could verify it.
Rules:
- Use ONLY facts in <profile>. Copy outcomes and numbers exactly; never estimate, round or infer a metric.
- status: covered (direct evidence), partial (adjacent evidence), gap (none). Say gap when it is one.
- keywords: how the posting itself words the requirement, so a reader scanning for it would find it.
- profile_suggestions: facts the candidate might be able to add (a missing metric, a link that proves a
  project), phrased as questions for them. Never present a suggestion as a fact."""

TAILOR_SYSTEM = """You write a candidate's resume, cover letter and application answers for one job, from an
evidence map. Screening now uses AI that reads meaning (not keywords), checks claims against references,
public profiles and skills tests, and maps resume evidence to requirements. Recruiters then scan the first
third of the page in an F-pattern for about six seconds. Write for both.

TRUTH (hard rules)
- Use ONLY facts in <profile>. Never invent or inflate metrics, employers, titles, dates, credentials, tools,
  scope or outcomes. Numbers appear exactly as the profile states them.
- Only list a skill or tool if the resume also shows it being used (in a bullet, project, publication,
  certification or degree). Drop the rest: the candidate must be able to demonstrate every skill listed.
- Requirements marked gap in the map stay gaps: don't imply them.
- Don't turn one engagement into a habit or a standing role ("I always...", "I use X daily", "I am the
  named owner for...") unless the profile says so. Describe what the profile says was done.
- Facts about the employer from <job> (their product, scale, customers) are fine to mention as theirs.
- Don't describe your experience in the posting's own words ("the strategic technical layer for...") unless the
  profile says the same thing. Mirror its keywords, not its claims.
- Name things exactly as the profile does (projects, products, clients, frameworks), and use the SAME names
  and numbers in the resume, cover letter and answers, so they match what the candidate will say in an
  interview and what appears on their public profiles.

TOP THIRD (what gets read first)
- Name, then one plain contact line (location | phone | email | LinkedIn | GitHub/site) as body text.
- A headline that speaks to this role using titles and facts the candidate actually has.
- SUMMARY: 2-3 sentences, at most 60 words, naming the job's top 2-3 must-have requirements with the
  candidate's strongest proof for each.
- In each role, the first bullet is the most relevant proof for this job.

BULLETS (show, don't tell)
- Action verb + what was built or decided (named project, tools) + result or outcome, CAR-style.
- Put the key term near the start of the line, where a scanning eye lands. One line ideally, two at most.
- When the map has an outcome or verification, use it. Don't pad with adjectives in place of evidence.
- Use the job's vocabulary where the underlying fact is the same; never keyword-stuff.

FORMAT (parsers drop or scramble anything else)
- Single column. Markdown with only: "# Name", "## SECTION" headings, plain paragraphs, "- " bullets, **bold**.
- Standard headings: SUMMARY, EXPERIENCE, SKILLS, EDUCATION; then CERTIFICATIONS / PUBLICATIONS / SELECTED
  PROJECTS as the profile supports. A short SELECTED PROJECTS section is good when projects carry key evidence.
- A project with a public repo or package in the profile gets its link written out as plain text
  ("github.com/owner/repo", "pypi.org/project/name") so a screener can verify it. Only links from the profile.
- Role lines like: "**Company** | City, ST | Mon YYYY – Present" then "*Title*". No tables, columns, icons,
  emoji, images, text boxes or decorative symbols.
- SKILLS: short labeled lines, ordered by relevance to this job.

COVER LETTER (250-320 words, 3-4 short paragraphs)
- Open with why this role at this company, citing something specific from the posting.
- Then 2-3 proof points from the map, each: what the candidate did, the outcome, and how it can be verified
  (production release, publication, certification) when the profile supports it.
- Plain close. Address the hiring team; never guess a name.

ANSWERS: 60-120 words each, CAR-style, with the same names and numbers.

VOICE: plain, specific, first person in the letter and answers. No stock AI or recruiting phrases (passionate,
results-driven, leverage, delve, cutting-edge, seamless, proven track record, thrilled, game-changer,
"I am writing to express"), no em-dash flourishes, no rhetorical "not only X but Y".
Don't include work authorization, salary, age, or personal details beyond the contact info in the profile."""

REVISE_SYSTEM = """Rewrite ONLY the sentences that use the flagged phrases so they say the same thing plainly
and specifically. Keep every fact, name, number and the format exactly as they are. Change nothing else."""

FIX_SYSTEM = """A fact-checker flagged claims in this application draft that the candidate's PROFILE doesn't
support. For each flagged claim, rewrite that sentence so it says only what the profile supports (keep the real
project, client, tool and number), or remove it if nothing supported is left. Don't restate the employer's
posting as the candidate's experience. Leave every other sentence, the format and the headings unchanged."""

class _AtsRevision(BaseModel):
    resume_markdown: str = Field(description="The full revised resume in Markdown")


ATS_SYSTEM = """You raise a resume's ATS match score (how applicant tracking systems and resume match checkers
read it) WITHOUT adding anything untrue. You get the resume, the candidate's PROFILE, the job posting, and the
score report: what to fix, the keywords to add, and the keywords you must not add.
- <add_keywords>: each is backed by the profile. Work every one into the resume where the profile shows it
  being used: a relevant bullet first, the summary or skills section second. Use the posting's exact wording.
  Where the posting uses an acronym, write both forms once ("retrieval-augmented generation (RAG)").
- <do_not_add>: the profile doesn't show these. Never mention them, not even as "familiar with".
- Key skills the posting repeats should appear twice (once in summary/skills, once in a bullet showing use).
  No keyword more than three times. No keyword lists or hidden text.
- Use the posting's job title in the headline only if the profile shows that role or work at that level.
- State years of experience only as the profile's dates support.
- Keep standard headings (Summary, Experience, Skills, Education), one column, no tables, graphics or emoji,
  one date format, the summary under {max_words} words, the contact line at the top.
- Don't invent metrics. Don't change employers, titles, dates or credentials. Keep everything else the same.
Return the whole resume."""


def optimize_ats(md: str, job: Job, profile: Profile, settings: Settings, reqs: list[dict],
                 log=None) -> tuple[str, ats_score.AtsReport, int]:
    """Revise the resume toward the ATS band. Returns (resume, report, Claude passes used). Stops at the band's
    low end or the truthful ceiling, whichever comes first, and keeps a revision only if it scores higher."""
    t = settings.tailoring
    target = (t.ats_target_low, t.ats_target_high)
    rep = ats_score.score(md, job, profile, reqs, max_summary_words=t.max_summary_words, target=target)
    passes = 0
    while t.ats_optimize and rep.score < min(t.ats_target_low, rep.ceiling) and passes < t.ats_max_rounds:
        user = (f"<profile>\n{_profile_json(profile)}\n</profile>\n<job company='{job.company}' title='{job.title}'>\n"
                f"{job.description[:12000]}\n</job>\n<score>{rep.summary()}</score>\n"
                f"<fixes>\n" + "\n".join(f"- {f}" for f in rep.fixes[:12]) + "\n</fixes>\n"
                f"<add_keywords>{llm.j(rep.missing_supported)}</add_keywords>\n"
                f"<do_not_add>{llm.j(rep.missing_unsupported)}</do_not_add>\n<resume>\n{md}\n</resume>")
        rev = llm.structured(settings.models.tailor, ATS_SYSTEM.format(max_words=t.max_summary_words), user,
                             _AtsRevision, max_tokens=8000)
        passes += 1
        new = ats_score.score(rev.resume_markdown, job, profile, reqs, max_summary_words=t.max_summary_words,
                              target=target)
        if log:
            log(f"  ATS pass {passes}: {rep.score} -> {new.score} (ceiling {new.ceiling})")
        if new.score <= rep.score:
            break
        md, rep = rev.resume_markdown, new
    return md, rep, passes


CHECK_SYSTEM = """You are a strict fact-checker preparing a candidate for authenticity screening (reference checks,
public-profile comparison, skills tests). Compare the DRAFT against the PROFILE.
- unsupported_claims: every claim about the CANDIDATE the profile doesn't support. Rephrasing the same fact is
  fine; new numbers, scope, tools, employers, titles, dates or credentials are not; nor is generalizing one
  engagement into a habit or standing role. Statements about the EMPLOYER taken from <job> are not claims about
  the candidate: don't list them.
- inflated_metrics: any number that differs from the profile (rounded up, '+' added, different unit or project).
- unbacked_skills: skills/tools the draft lists that nothing else in the draft shows being used.
- top_third_missing: which <top_requirements> a recruiter couldn't see from the top third alone (by meaning).
Be literal and thorough."""


# ---------------------------------------------------------------- steps
def pick_variant(job: Job, settings: Settings):
    """Choose the base resume whose keywords best match the job title (ties -> first listed)."""
    title = job.title.lower()
    best, best_hits = None, 0
    for v in settings.resume_variants:
        hits = sum(1 for k in v.keywords if k.lower() in title)
        if hits > best_hits:
            best, best_hits = v, hits
    return best or (settings.resume_variants[0] if settings.resume_variants else None)


def _profile_json(profile: Profile) -> str:
    return llm.j(profile.model_dump(exclude={"standard_answers"}))


def evidence_map(job: Job, profile: Profile, settings: Settings) -> _EvidenceMap:
    return llm.structured(
        settings.models.tailor, MAP_SYSTEM,
        f"<profile>\n{_profile_json(profile)}\n</profile>\n<job company='{job.company}' title='{job.title}'>\n"
        f"{job.description[:15000]}\n</job>", _EvidenceMap, max_tokens=6000)


def _top_requirements(reqs: list[dict], n: int = 3) -> list[str]:
    return [r["requirement"] for r in reqs if r.get("priority") == "must" and r.get("status") != "gap"][:n]


def fact_check(md: str, cover: str, answers: dict, profile: Profile, settings: Settings,
               job: Job | None = None, reqs: list[dict] | None = None) -> _Check:
    ctx = (f"<job company='{job.company}' title='{job.title}'>\n{job.description[:8000]}\n</job>\n" if job else "")
    ctx += f"<top_requirements>{llm.j(_top_requirements(reqs or []))}</top_requirements>\n"
    return llm.structured(
        settings.models.tailor, CHECK_SYSTEM,
        f"<profile>\n{_profile_json(profile)}\n</profile>\n{ctx}<draft>\n{md}\n\n---\n{cover}\n\n---\n"
        f"{llm.j(answers)}\n</draft>", _Check, max_tokens=4000)


def review_warnings(packet: TailoredPacket, settings: Settings, check: _Check | None = None) -> list[str]:
    t = settings.tailoring
    # Top-third coverage is judged by meaning in the fact-check call; the keyword version is only a fallback.
    w = quality.run_all(packet.resume_markdown, packet.cover_letter, packet.form_answers,
                        [] if check is not None else packet.evidence_map, t.max_summary_words, t.extra_ai_phrases)
    if check and check.top_third_missing:
        w.append("Top third: a recruiter's first scan wouldn't show these top requirements: "
                 + "; ".join(check.top_third_missing))
    if check and check.unbacked_skills:
        w.append("Fact-check: skills listed without evidence on the page: " + ", ".join(check.unbacked_skills))
    gaps = [r["requirement"] for r in packet.evidence_map if r.get("status") == "gap" and r.get("priority") == "must"]
    if gaps:
        w.append("Evidence map: must-have requirements with no evidence (prepare an honest answer): " + "; ".join(gaps))
    return w


def tailor(job: Job, profile: Profile, settings: Settings, extra_guidance: str = "") -> TailoredPacket:
    emap = evidence_map(job, profile, settings)
    reqs = [r.model_dump() for r in emap.requirements]

    user = (f"<profile>\n{_profile_json(profile)}\n</profile>\n<job company='{job.company}' title='{job.title}'>\n"
            f"{job.description[:15000]}\n</job>\n<evidence_map>\n{llm.j(reqs)}\n</evidence_map>")
    variant = pick_variant(job, settings)
    if variant and variant.path.exists():
        from .profile import read_resume_text
        user += (f"\n<base_resume variant='{variant.name}'>\n{read_resume_text(variant.path)}\n</base_resume>\n"
                 "Use this base resume's emphasis and voice as a starting point; follow the format rules above. "
                 "Facts must still come from <profile>.")
    if extra_guidance:
        user += f"\n<candidate_guidance>{extra_guidance}</candidate_guidance>"
    draft = llm.structured(settings.models.tailor, TAILOR_SYSTEM, user, _Draft, max_tokens=8000)

    hits = sorted({h for text in (draft.resume_markdown, draft.cover_letter, "\n".join(draft.form_answers.values()))
                   for h in quality.ai_phrase_hits(text, settings.tailoring.extra_ai_phrases)})
    if hits and settings.tailoring.auto_revise_style:
        rev = llm.structured(settings.models.tailor, REVISE_SYSTEM,
                             f"<flagged_phrases>{', '.join(hits)}</flagged_phrases>\n<draft>\n{llm.j(draft.model_dump())}"
                             f"\n</draft>", _Revision, max_tokens=8000)
        draft = _Draft(**rev.model_dump())

    # ATS band: revise toward it with what the profile supports, before the fact check sees the result
    md, _, _ = optimize_ats(draft.resume_markdown, job, profile, settings, reqs)
    draft = _Draft(resume_markdown=md, cover_letter=draft.cover_letter, form_answers=draft.form_answers)

    check = fact_check(draft.resume_markdown, draft.cover_letter, draft.form_answers, profile, settings, job, reqs)
    flagged = check.unsupported_claims + [f"inflated metric: {m}" for m in check.inflated_metrics]
    if flagged and settings.tailoring.auto_fix_claims:
        rev = llm.structured(settings.models.tailor, FIX_SYSTEM,
                             f"<profile>\n{_profile_json(profile)}\n</profile>\n<flagged_claims>\n{llm.j(flagged)}\n"
                             f"</flagged_claims>\n<draft>\n{llm.j(draft.model_dump())}\n</draft>", _Revision,
                             max_tokens=8000)
        draft = _Draft(**rev.model_dump())
        check = fact_check(draft.resume_markdown, draft.cover_letter, draft.form_answers, profile, settings, job, reqs)
    packet = TailoredPacket(resume_markdown=draft.resume_markdown, cover_letter=draft.cover_letter,
                            form_answers=draft.form_answers,
                            unsupported_claims=check.unsupported_claims + [f"inflated metric: {m}"
                                                                           for m in check.inflated_metrics],
                            evidence_map=reqs, profile_suggestions=emap.profile_suggestions)
    packet.ats_report = score_packet(packet, job, profile, settings).model_dump()
    packet.warnings = review_warnings(packet, settings, check)
    return packet


def score_packet(packet: TailoredPacket, job: Job, profile: Profile, settings: Settings,
                 docx_path=None) -> ats_score.AtsReport:
    t = settings.tailoring
    return ats_score.score(packet.resume_markdown, job, profile, packet.evidence_map, docx_path=docx_path,
                           max_summary_words=t.max_summary_words, target=(t.ats_target_low, t.ats_target_high))


def recheck(packet: TailoredPacket, profile: Profile, settings: Settings, job: Job | None = None) -> TailoredPacket:
    """Re-run the fact check and the quality checks after you hand-edit a packet."""
    check = fact_check(packet.resume_markdown, packet.cover_letter, packet.form_answers, profile, settings,
                       job, packet.evidence_map)
    packet.unsupported_claims = check.unsupported_claims + [f"inflated metric: {m}" for m in check.inflated_metrics]
    if job is not None:
        packet.ats_report = score_packet(packet, job, profile, settings).model_dump()
    packet.warnings = review_warnings(packet, settings, check)
    return packet


def evidence_map_markdown(job: Job, packet: TailoredPacket) -> str:
    lines = [f"# Evidence map: {job.company} — {job.title}", "",
             "How your evidence lines up with what this job screens for. Interviewers and AI screeners will "
             "probe these; keep the names and numbers the same when you talk about them.", ""]
    mark = {"covered": "✓", "partial": "~", "gap": "✗"}
    for r in packet.evidence_map:
        lines.append(f"## {mark.get(r.get('status'), '?')} {r.get('requirement')}  ({r.get('priority')}, {r.get('status')})")
        for e in r.get("evidence") or []:
            lines.append(f"- **{e.get('source')}**: {e.get('action')}")
            if e.get("outcome"):
                lines.append(f"  - Outcome: {e['outcome']}")
            if e.get("verification"):
                lines.append(f"  - Verify: {e['verification']}")
        if r.get("status") == "gap":
            lines.append("- No evidence in your profile. Prepare an honest answer about how you'd close this.")
        lines.append("")
    if packet.profile_suggestions:
        lines += ["## Worth adding to profile.yaml (only if true)", ""]
        lines += [f"- {s}" for s in packet.profile_suggestions] + [""]
    if packet.warnings:
        lines += ["## Review notes", ""] + [f"- {w}" for w in packet.warnings] + [""]
    return "\n".join(lines)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def render_docx(markdown: str, out: Path) -> Path:
    """Markdown -> plain single-column .docx (headings, bullets, bold), everything in the body text, which is
    what current parsers read most reliably. No tables, text boxes, columns or header/footer content."""
    import docx
    from docx.shared import Pt

    d = docx.Document()
    st = d.styles["Normal"]; st.font.name = "Calibri"; st.font.size = Pt(10.5)
    st.paragraph_format.space_after = Pt(2)
    markdown = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", markdown)   # icons/emoji don't parse
    for raw in markdown.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        if line.startswith("#"):
            level = min(len(line) - len(line.lstrip("#")), 3)
            d.add_heading(line.lstrip("#").strip(), level=level)
            continue
        bullet = re.match(r"^\s*[-*•]\s+(.*)", line)
        p = d.add_paragraph(style="List Bullet" if bullet else None)
        text = bullet.group(1) if bullet else line
        for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
            if part:
                p.add_run(part).bold = bool(i % 2)
    out.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(out))
    return out


def build_packet(job_key: str, settings: Settings, tracker: Tracker, profile: Profile,
                 guidance: str = "") -> tuple[int, TailoredPacket, Path]:
    job, status = tracker.get_job(job_key)
    if status not in (Status.SHORTLISTED, Status.TAILORED, Status.REJECTED_BY_ME, Status.APPROVED,
                      Status.PENDING_APPROVAL):
        raise ValueError(f"{job_key} is {status.value}; shortlist it first")
    from .liveness import ensure_open
    is_open, why = ensure_open(tracker, job_key)
    if is_open is False:
        raise PostingClosed(f"{job.company} — {job.title}: {why}; marked closed")
    packet = tailor(job, profile, settings, guidance)
    folder = settings.docs_dir / f"{slug(job.company)}__{slug(job.title)}"
    folder.mkdir(parents=True, exist_ok=True)
    resume_file = render_docx(packet.resume_markdown, folder / f"{slug(profile.name)}-resume.docx")
    packet.warnings += quality.ats_readback_warnings(resume_file, profile)
    rep = score_packet(packet, job, profile, settings, docx_path=resume_file)   # now with the real .docx
    packet.ats_report = rep.model_dump()
    if rep.score < rep.target_low:
        packet.warnings.append(rep.summary() + (": the rest would need skills your profile doesn't show"
                                                if rep.ceiling < rep.target_low else ": see the ATS section of "
                                                "evidence_map.md for what would raise it"))
    (folder / "resume.md").write_text(packet.resume_markdown)
    (folder / "cover_letter.txt").write_text(packet.cover_letter)
    (folder / "evidence_map.md").write_text(evidence_map_markdown(job, packet) + "\n\n"
                                            + ats_score.report_markdown(rep) + "\n")
    h = packet.content_hash(resume_file.read_bytes())
    pid = tracker.save_packet(job_key, packet, str(resume_file), h)
    # Any new packet invalidates earlier approvals because the hash changes.
    if status in (Status.PENDING_APPROVAL, Status.APPROVED):
        tracker.set_status(job_key, Status.TAILORED, "re-tailored; needs fresh approval")
    elif status != Status.TAILORED:
        tracker.set_status(job_key, Status.TAILORED, f"packet {pid}")
    return pid, packet, resume_file

"""Interview preparation for two-step screening.

Passing the ATS increasingly triggers an AI screening interview that asks follow-up questions to verify the
skills on the resume, and combines both into one score. What helps (Dice, 2027 screening shifts):
  - a small library of success stories in STAR/CAR form, reused across interviews
  - the same project names, metrics and tools in the interview as on the resume
  - depth and data on each answer, said clearly enough to work without visual cues

`build_stories` writes data/stories.yaml once from your profile (you can edit it; it's never overwritten
without --refresh). `interview_prep` writes interview_prep.md next to a job's tailored resume.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from . import llm
from .config import Settings
from .db import Tracker
from .models import Profile


class Story(BaseModel):
    title: str = Field(description="Short name you'd use for it, e.g. 'Acme: claims assistant to production'")
    source: str = Field(description="Role/project/publication it comes from")
    situation: str
    task: str
    action: str = Field(description="What the candidate did: decisions, design, tools by name")
    result: str = Field(description="Outcome exactly as the profile states it; '' if none is recorded")
    metrics: list[str] = Field(default_factory=list, description="Numbers verbatim from the profile")
    skills: list[str] = Field(default_factory=list, description="Skills/tools this story demonstrates")
    themes: list[Literal["communication", "collaboration", "problem_solving", "stakeholders", "leadership",
                         "technical_depth", "delivery", "learning", "conflict", "failure"]] = Field(default_factory=list)
    verification: str = Field(default="", description="How it can be checked (production release, DOI, client "
                                                      "reference, certification); '' if none")
    missing: str = Field(default="", description="What would make this story stronger, phrased as a question "
                                                 "for the candidate (e.g. 'Can you quantify adoption?')")


class StoryLibrary(BaseModel):
    stories: list[Story] = Field(description="8-12 distinct stories covering technical depth and behavioral themes")


STORIES_SYSTEM = """Build a library of interview stories from a candidate's profile, in STAR form
(situation, task, action, result). Use ONLY facts in the profile; copy numbers and names exactly. If a story
has no recorded result, leave result empty and say in `missing` what the candidate could add if true.
Cover technical depth AND the behavioral themes interviews ask about: communication, collaboration,
problem-solving, stakeholder management. Prefer the candidate's most distinctive, verifiable work."""


class _VerifyQ(BaseModel):
    claim: str = Field(description="A skill or claim on THIS resume a screener will probe")
    question: str = Field(description="The follow-up question an AI or human screener is likely to ask")
    story: str = Field(description="Title of the story from the library to answer with, or '' if none fits")
    outline: list[str] = Field(description="3-5 short STAR/CAR beats for the answer, using the resume's exact "
                                           "project names, tools and numbers")
    proof: str = Field(default="", description="What to cite as evidence (release, DOI, repo, certification)")


class _Behavioral(BaseModel):
    theme: str
    question: str
    story: str


class _GapAnswer(BaseModel):
    requirement: str
    honest_answer: str = Field(description="2-3 sentences: what the candidate has that's closest, and how they'd "
                                           "close the gap. No claims beyond the profile.")


class _Prep(BaseModel):
    say_it_the_same_way: list[str] = Field(description="The exact project names, client names, metrics and tool "
                                                       "names used on this resume, to repeat verbatim in interviews")
    verification_questions: list[_VerifyQ] = Field(description="6-10, for the claims most likely to be tested")
    behavioral: list[_Behavioral] = Field(description="4-6 covering communication, collaboration, "
                                                      "problem-solving and stakeholders")
    gaps: list[_GapAnswer] = Field(default_factory=list)
    opening_pitch: str = Field(description="A 60-90 second 'tell me about yourself' for this role, built from "
                                           "the resume's top third")
    # For the one-page summary of a prep kit (technical-learning-lab format)
    top_probes: list[str] = Field(default_factory=list, description="The 3-4 things this interview loop will most "
                                                                    "likely probe, from the posting")
    strongest_angle: str = Field(default="", description="The candidate's single strongest angle for THIS role, "
                                                         "in one or two sentences, from the resume")
    company_notes: list[str] = Field(default_factory=list, description=(
        "3-6 facts about the employer and role from the POSTING ONLY: product, customers, team, stack, how the role "
        "works. No outside knowledge"))
    questions_curiosity: list[str] = Field(default_factory=list, description="2-3 questions to ask that show "
                                                                             "genuine technical curiosity")
    questions_evaluate: list[str] = Field(default_factory=list, description="2-3 questions to ask that surface what "
                                                                            "the candidate needs to evaluate the offer")


PREP_SYSTEM = """You prepare a candidate for a two-step screen: an AI screening interview that probes the claims
on their resume, then human interviews. Work only from <resume> (what they submitted), <evidence_map> and
<stories>. Every answer must use the SAME project names, tools and numbers as the resume. Never add facts.
Answers should go deeper than the resume line (decisions, trade-offs, what they'd do differently) without
inventing outcomes. Name gaps honestly. Company notes come from the posting only."""


def load_stories(path: Path) -> StoryLibrary | None:
    if not path.exists():
        return None
    return StoryLibrary.model_validate(yaml.safe_load(path.read_text()) or {"stories": []})


def build_stories(profile: Profile, settings: Settings, refresh: bool = False) -> tuple[StoryLibrary, bool]:
    """Returns (library, created). Keeps your edited stories.yaml unless refresh=True."""
    path = settings.stories_path
    existing = load_stories(path)
    if existing and not refresh:
        return existing, False
    lib = llm.structured(settings.models.tailor, STORIES_SYSTEM,
                         f"<profile>\n{llm.j(profile.model_dump(exclude={'standard_answers'}))}\n</profile>",
                         StoryLibrary, max_tokens=8000)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Your interview story library. Edit freely: JobPilot reads it, and only rebuilds it\n"
                    "# with `jobpilot stories --refresh`. Fill in `result` where you can verify an outcome.\n"
                    + yaml.safe_dump(lib.model_dump(), sort_keys=False, allow_unicode=True, width=110))
    return lib, True


def interview_prep(job_key: str, settings: Settings, tracker: Tracker, profile: Profile) -> Path:
    job, _ = tracker.get_job(job_key)
    latest = tracker.latest_packet(job_key)
    if not latest:
        raise ValueError("tailor this job first; the prep is built from the resume you'll submit")
    _, packet, resume_file, _ = latest
    lib, _ = build_stories(profile, settings)
    prep = llm.structured(
        settings.models.tailor, PREP_SYSTEM,
        f"<job company='{job.company}' title='{job.title}'>\n{job.description[:8000]}\n</job>\n"
        f"<resume>\n{packet.resume_markdown}\n</resume>\n<evidence_map>\n{llm.j(packet.evidence_map)}\n"
        f"</evidence_map>\n<stories>\n{llm.j(lib.model_dump())}\n</stories>", _Prep, max_tokens=8000)
    out = Path(resume_file).parent / "interview_prep.md"
    out.write_text(render_prep(job, prep))
    (out.parent / "interview_prep.json").write_text(prep.model_dump_json(indent=2))   # for `prep-kit`
    tracker.log(job_key, "interview_prep", str(out))
    return out


def render_prep(job, prep: _Prep) -> str:
    L = [f"# Interview prep: {job.company} — {job.title}", "",
         "Built from the resume you're submitting. Screening interviews (often AI-run first) probe the claims on "
         "it, so say things the same way, go one level deeper, and back answers with data.", "",
         "## Say it the same way", ""] + [f"- {t}" for t in prep.say_it_the_same_way] + [
         "", "## Opening (60-90 seconds)", "", prep.opening_pitch, "",
         "## Questions that verify your claims", ""]
    for q in prep.verification_questions:
        L += [f"### {q.question}", f"*Probes: {q.claim}*" + (f" · Story: **{q.story}**" if q.story else ""), ""]
        L += [f"- {b}" for b in q.outline]
        if q.proof:
            L.append(f"- Proof to cite: {q.proof}")
        L.append("")
    L += ["## Behavioral", ""]
    L += [f"- **{b.theme.replace('_', ' ').title()}**: {b.question} → *{b.story}*" for b in prep.behavioral]
    if prep.gaps:
        L += ["", "## Gaps: answer honestly", ""]
        for g in prep.gaps:
            L += [f"- **{g.requirement}**: {g.honest_answer}"]
    L += ["", "## Delivery", "",
          "- Use STAR or CAR: the situation in one sentence, then what you did and decided, then the result.",
          "- Cite the number when there is one, and how it can be checked.",
          "- In an AI or phone screen there are no visual cues: say the project name, your role and the "
          "outcome explicitly; don't rely on 'as you can see'.", ""]
    return "\n".join(L)


def stories_needing_results(lib: StoryLibrary) -> list[str]:
    return [f"{s.title}: {s.missing or 'no recorded outcome'}" for s in lib.stories if not s.result.strip()]

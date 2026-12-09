"""Hand a job's interview prep to technical-learning-lab (github.com/mtibebu/technical-learning-lab).

That lab's `mock-interview` skill reads `topics/interview-prep/<company-role-slug>-prep-kit.md` and practises
with its story bank and gap list instead of generic questions. `export_prep_kit` writes that file in the
format of the lab's `interview-prep-kit` skill, built from what JobPilot already knows about the job:

  1. One-page summary: role, company, what the loop will probe, your strongest angle, the ATS-checked resume
  2. Requirement-by-requirement mapping: the evidence map, with honest framing for each gap
  3. STAR story bank: your story library entries this role draws on, tagged with what they demonstrate
  4. Company/domain cheat sheet: facts from the posting, to verify closer to the interview
  5. Questions to ask

plus a JobPilot section with the exact names and numbers to repeat and the questions that will verify your
claims. It then adds or updates the company's row in the lab's TRAINING.md ("Company / role prep").
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from .config import Settings
from .db import Tracker
from .models import Profile
from .prep import StoryLibrary, _Prep, build_stories, interview_prep
from .tailor import slug


MARKER = "_Built by JobPilot"


def kit_slugs(company: str, title: str) -> tuple[str, str]:
    """(company-slug, company-role-slug) as the lab names files: 'acme', 'acme-machine-learning-engineer'."""
    core = re.sub(r"\(.*?\)|\s[-–—|,].*$", "", title).strip()
    return slug(company), f"{slug(company)}-{slug(core)}"


def _story_lookup(lib: StoryLibrary, title: str):
    t = title.strip().lower()
    return next((s for s in lib.stories if s.title.strip().lower() == t), None)


def render_prep_kit(job, packet, prep: _Prep, lib: StoryLibrary, resume_file: str, ats: dict | None) -> str:
    L = [f"# Prep kit: {job.company} — {job.title}", "",
         f"{MARKER} on {date.today().isoformat()} from the resume submitted for this role "
         f"(`{resume_file}`). Facts come only from that resume and the candidate's profile; edit freely._", "",
         "## One-page summary", "",
         f"- **Role:** {job.title}, {job.company}" + (f" ({job.location})" if job.location else ""),
         f"- **Posting:** {job.url}"]
    if prep.top_probes:
        L.append("- **This loop will most likely probe:**")
        L += [f"  - {p}" for p in prep.top_probes[:4]]
    if prep.strongest_angle:
        L.append(f"- **Your strongest angle:** {prep.strongest_angle}")
    if ats:
        L.append(f"- **Resume ATS match:** {ats.get('score')}/100 (ceiling {ats.get('ceiling')})")
    L += ["", "**Opening (60-90 seconds):** " + prep.opening_pitch, ""]

    # 2. requirements -> evidence, gaps framed honestly
    gap_text = {g.requirement.strip().lower(): g.honest_answer for g in prep.gaps}
    L += ["## Requirement-by-requirement mapping", "",
          "| Requirement | Evidence from the resume | Status |", "|---|---|---|"]
    mark = {"covered": "✓ covered", "partial": "~ partial", "gap": "✗ gap"}
    for r in packet.evidence_map:
        ev = "; ".join(
            f"{e.get('source', '')}: {e.get('action', '')}" + (f" → {e['outcome']}" if e.get("outcome") else "")
            + (f" [{e['verification']}]" if e.get("verification") else "")
            for e in r.get("evidence", [])) or "—"
        req = r.get("requirement", "")
        if r.get("status") != "covered":
            frame = gap_text.get(req.strip().lower())
            if frame:
                ev += f"<br>**How to address it:** {frame}"
        L.append(f"| {req} ({r.get('priority', '')}) | {ev.replace('|', '/')} | {mark.get(r.get('status'), '')} |")
    leftover = [g for g in prep.gaps if g.requirement.strip().lower() not in
                {r.get("requirement", "").strip().lower() for r in packet.evidence_map}]
    if leftover:
        L += ["", "Other gaps:"] + [f"- **{g.requirement}:** {g.honest_answer}" for g in leftover]
    L.append("")

    # 3. story bank: the stories this prep uses, in STAR form, from the library (never re-invented)
    wanted = [q.story for q in prep.verification_questions if q.story] + [b.story for b in prep.behavioral if b.story]
    seen, stories = set(), []
    for title in wanted:
        s = _story_lookup(lib, title)
        if s and s.title not in seen:
            seen.add(s.title); stories.append(s)
    for s in lib.stories:                                  # fill to at least 4 from the library
        if len(stories) >= 4:
            break
        if s.title not in seen:
            seen.add(s.title); stories.append(s)
    L += ["## STAR story bank", ""]
    for s in stories[:8]:
        tags = [t.replace("_", " ") for t in s.themes] + s.skills[:4]
        L += [f"### {s.title}", f"_Tags: {', '.join(tags)}_" if tags else "", "",
              f"- **Situation:** {s.situation}", f"- **Task:** {s.task}", f"- **Action:** {s.action}",
              f"- **Result:** {s.result or '(not recorded: ' + (s.missing or 'add the outcome, only if you can verify it') + ')'}"]
        if s.metrics:
            L.append(f"- **Numbers:** {', '.join(s.metrics)}")
        if s.verification:
            L.append(f"- **Proof:** {s.verification}")
        L.append("")

    # 4. cheat sheet
    L += ["## Company / domain cheat sheet", "",
          "_From the job posting. Verify anything time-sensitive (funding, launches, team changes) closer to the "
          "interview._", ""]
    L += [f"- {n}" for n in prep.company_notes] or ["- (add notes)"]
    L.append("")

    # 5. questions to ask
    L += ["## Questions to ask", "", "**Technical curiosity:**"]
    L += [f"- {q}" for q in prep.questions_curiosity] or ["- (add)"]
    L += ["", "**To evaluate the offer:**"]
    L += [f"- {q}" for q in prep.questions_evaluate] or ["- (add)"]
    L.append("")

    # JobPilot extras that make mock interviews sharper
    L += ["## From JobPilot: what screeners will verify", "",
          "**Say it the same way** (exact names and numbers on the resume):", ""]
    L += [f"- {x}" for x in prep.say_it_the_same_way]
    L += ["", "**Questions that will probe your claims:**", ""]
    for q in prep.verification_questions:
        L.append(f"- {q.question} _(probes: {q.claim}" + (f"; story: {q.story}" if q.story else "") + ")_")
    if prep.behavioral:
        L += ["", "**Behavioral:**", ""]
        L += [f"- {b.theme.replace('_', ' ')}: {b.question} → _{b.story}_" for b in prep.behavioral]
    L.append("")
    return "\n".join(L)


def update_training(lab: Path, company: str, rel_path: str) -> str:
    """Add or update the company's row in TRAINING.md's 'Company / role prep' table. Returns what changed."""
    tm = lab / "TRAINING.md"
    if not tm.exists():
        return "no TRAINING.md in the lab; skipped the index"
    lines = tm.read_text().split("\n")
    start = next((i for i, l in enumerate(lines) if l.startswith("## ") and "company" in l.lower()
                  and "prep" in l.lower()), None)
    if start is None:
        return "no 'Company / role prep' section in TRAINING.md; skipped the index"
    first = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("|")
                  or lines[i].startswith("## ")), None)
    rows = []
    if first is not None and lines[first].startswith("|"):
        i = first
        while i < len(lines) and lines[i].startswith("|"):
            rows.append(i); i += 1
    today = date.today().isoformat()
    note = f"prep kit: `{rel_path}` (from JobPilot)"
    for i in rows[2:]:                                     # skip header + separator
        cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
        if cells and cells[0].lower() == company.lower():
            while len(cells) < 4:
                cells.append("")
            if cells[1] in ("", "not started"):
                cells[1] = "in progress"
            cells[2] = today
            if rel_path not in cells[3]:
                cells[3] = (cells[3] + "; " if cells[3] else "") + note
            lines[i] = "| " + " | ".join(cells) + " |"
            tm.write_text("\n".join(lines))
            return f"updated {company}'s row in TRAINING.md"
    at = (rows[-1] + 1) if rows else start + 1
    lines.insert(at, f"| {company} | in progress | {today} | {note} |")
    tm.write_text("\n".join(lines))
    return f"added {company} to TRAINING.md"


def export_prep_kit(job_key: str, settings: Settings, tracker: Tracker, profile: Profile,
                    lab: Path | None = None, force: bool = False) -> tuple[Path, list[str]]:
    """Write the prep kit (next to the resume, and into the lab if one is set). Returns (main path, notes)."""
    job, _ = tracker.get_job(job_key)
    latest = tracker.latest_packet(job_key)
    if not latest:
        raise ValueError("tailor this job first; the prep kit is built from the resume you'll submit")
    _, packet, resume_file, _ = latest
    folder = Path(resume_file).parent
    notes = []
    pj = folder / "interview_prep.json"
    if not pj.exists():
        interview_prep(job_key, settings, tracker, profile)          # one Claude call
        notes.append(f"built interview prep first ({folder / 'interview_prep.md'})")
    prep = _Prep.model_validate(json.loads(pj.read_text()))
    lib, _ = build_stories(profile, settings)
    md = render_prep_kit(job, packet, prep, lib, resume_file, packet.ats_report or None)
    _, role_slug = kit_slugs(job.company, job.title)
    local = folder / f"{role_slug}-prep-kit.md"
    local.write_text(md)
    lab = Path(lab).expanduser() if lab else (Path(settings.interview.lab_dir).expanduser()
                                              if settings.interview.lab_dir else None)
    if not lab:
        tracker.log(job_key, "prep_kit", str(local))
        return local, notes
    if not (lab / "topics").exists() and not (lab / "TRAINING.md").exists():
        raise ValueError(f"{lab} doesn't look like a technical-learning-lab clone (no TRAINING.md or topics/)")
    rel = f"topics/interview-prep/{role_slug}-prep-kit.md"
    dest = lab / rel
    if dest.exists() and MARKER not in dest.read_text():
        # A kit you built yourself (e.g. with the lab's interview-prep-kit skill): never replaced
        rel = f"topics/interview-prep/{role_slug}-jobpilot-prep-kit.md"
        dest = lab / rel
        notes.append(f"kept your own {role_slug}-prep-kit.md; JobPilot's version is {dest.name}. In mock "
                     f"interviews, ask Claude to use both")
    if dest.exists() and dest.read_text() != md and not force:
        raise FileExistsError(f"{dest} already exists (you may have edited it). Use --force to replace it; "
                              f"the new version is at {local}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(md)
    notes.append(update_training(lab, job.company, rel))
    tracker.log(job_key, "prep_kit", str(dest))
    return dest, notes

"""Hand-off to technical-learning-lab: a prep kit its mock-interview skill reads, and a TRAINING.md row."""
import json

import pytest
import yaml
from typer.testing import CliRunner

from jobpilot import cli, labkit
from jobpilot.config import Settings
from jobpilot.db import Tracker
from jobpilot.models import Job, Profile, TailoredPacket

JOB = Job(source="greenhouse", external_id="acme/1", company="Acme AI", title="Senior Machine Learning Engineer (Remote)",
          url="https://job-boards.greenhouse.io/acme/jobs/1", location="Remote - US", description="RAG, MCP, Kubernetes.")
PROFILE = Profile(name="Alex Rivera", email="alex@example.com", skills=["Python", "RAG"])
PREP = {
    "say_it_the_same_way": ["Northwind support assistant", "18% lower handle time"],
    "verification_questions": [{"claim": "RAG in production", "question": "How did you evaluate retrieval quality?",
                                "story": "Support assistant to production", "outline": ["S", "A", "R"],
                                "proof": "release notes"}],
    "behavioral": [{"theme": "stakeholders", "question": "Tell me about a tough customer.",
                    "story": "Logistics discovery workshops"}],
    "gaps": [{"requirement": "Kubernetes operations",
              "honest_answer": "I've deployed on managed containers; I'd ramp on cluster operations quickly."}],
    "opening_pitch": "I build RAG systems that reach production.",
    "top_probes": ["RAG evaluation", "customer discovery", "Kubernetes"],
    "strongest_angle": "Shipped a RAG assistant used by 300 agents.",
    "company_notes": ["Acme AI sells support automation to logistics companies (from the posting)."],
    "questions_curiosity": ["How do you evaluate retrieval changes before release?"],
    "questions_evaluate": ["What does success look like in the first 90 days?"],
}
STORIES = {"stories": [
    {"title": "Support assistant to production", "source": "Northwind", "situation": "Slow support",
     "task": "Cut handle time", "action": "Built RAG with LangGraph and MCP tools", "result": "18% lower handle time",
     "metrics": ["18%", "300 agents"], "skills": ["RAG", "LangGraph"], "themes": ["technical_depth", "delivery"],
     "verification": "release notes", "missing": ""},
    {"title": "Logistics discovery workshops", "source": "Northwind", "situation": "Unclear priorities",
     "task": "Pick ML use cases", "action": "Ran workshops with executives", "result": "",
     "metrics": [], "skills": [], "themes": ["stakeholders"], "verification": "", "missing": "How many use cases shipped?"},
]}
LAB_TRAINING = """# Training index

## Company / role prep (FDE & similar)

| Company | Status | Last touched | Notes |
|---|---|---|---|
| AWS | not started | — | cloud platform prep |

## Interview skill tracks

| Track | Status | Last touched | Notes |
|---|---|---|---|
| Behavioral | not started | — | |
"""


@pytest.fixture
def setup(tmp_path):
    s = Settings(data_dir=tmp_path / "data")
    s.data_dir.mkdir(parents=True)
    s.stories_path.write_text(yaml.safe_dump(STORIES))
    t = Tracker(s.db_path)
    t.upsert_job(JOB)
    folder = tmp_path / "data" / "applications" / "acme"
    folder.mkdir(parents=True)
    resume = folder / "alex-rivera-resume.docx"
    resume.write_bytes(b"docx")
    pk = TailoredPacket(resume_markdown="# Alex Rivera", cover_letter="Hi", ats_report={"score": 93, "ceiling": 96},
                        evidence_map=[
                            {"requirement": "RAG in production", "priority": "must", "status": "covered", "evidence": [
                                {"source": "Northwind: support assistant", "action": "Built RAG",
                                 "outcome": "18% lower handle time", "verification": "release notes"}]},
                            {"requirement": "Kubernetes operations", "priority": "must", "status": "gap", "evidence": []}])
    t.save_packet(JOB.key, pk, str(resume), "h")
    (folder / "interview_prep.json").write_text(json.dumps(PREP))
    lab = tmp_path / "technical-learning-lab"
    (lab / "topics").mkdir(parents=True)
    (lab / "TRAINING.md").write_text(LAB_TRAINING)
    return s, t, lab, folder


def test_slugs_match_the_lab():
    assert labkit.kit_slugs("Acme AI", "Senior Machine Learning Engineer (Remote)") == \
        ("acme-ai", "acme-ai-senior-machine-learning-engineer")
    assert labkit.kit_slugs("Acme", "Solutions Architect - New York")[1] == "acme-solutions-architect"


def test_prep_kit_has_the_labs_sections_from_real_material(setup):
    s, t, lab, folder = setup
    out, notes = labkit.export_prep_kit(JOB.key, s, t, PROFILE, lab)
    assert out == lab / "topics/interview-prep/acme-ai-senior-machine-learning-engineer-prep-kit.md"
    md = out.read_text()
    for h in ("## One-page summary", "## Requirement-by-requirement mapping", "## STAR story bank",
              "## Company / domain cheat sheet", "## Questions to ask"):
        assert h in md
    assert "Shipped a RAG assistant used by 300 agents." in md and "ATS match:** 93/100" in md
    assert "✗ gap" in md and "ramp on cluster operations" in md               # the gap, framed honestly
    assert "### Support assistant to production" in md and "**Result:** 18% lower handle time" in md
    assert "(not recorded: How many use cases shipped?)" in md                 # never a guessed outcome
    assert "Verify anything time-sensitive" in md
    assert (folder / "acme-ai-senior-machine-learning-engineer-prep-kit.md").exists()   # copy next to the resume
    tm = (lab / "TRAINING.md").read_text()
    assert "| Acme AI | in progress |" in tm and "acme-ai-senior-machine-learning-engineer-prep-kit.md" in tm
    assert tm.index("| Acme AI |") < tm.index("## Interview skill tracks")   # in the right table
    assert any("added Acme AI" in n for n in notes)


def test_existing_row_updated_and_edits_protected(setup):
    s, t, lab, _ = setup
    (lab / "TRAINING.md").write_text(LAB_TRAINING.replace("| AWS | not started | — | cloud platform prep |",
                                                          "| AWS | not started | — | cloud platform prep |\n"
                                                          "| Acme AI | not started | — | met the team |"))
    out, notes = labkit.export_prep_kit(JOB.key, s, t, PROFILE, lab)
    tm = (lab / "TRAINING.md").read_text()
    assert tm.count("| Acme AI |") == 1 and "met the team; prep kit:" in tm and "| Acme AI | in progress |" in tm
    out.write_text(out.read_text() + "\nMy own notes")                          # the user edits the kit
    with pytest.raises(FileExistsError):
        labkit.export_prep_kit(JOB.key, s, t, PROFILE, lab)
    labkit.export_prep_kit(JOB.key, s, t, PROFILE, lab, force=True)
    assert "My own notes" not in out.read_text()


def test_without_a_lab_and_with_a_wrong_folder(setup, tmp_path):
    s, t, _, folder = setup
    out, _ = labkit.export_prep_kit(JOB.key, s, t, PROFILE)
    assert out == folder / "acme-ai-senior-machine-learning-engineer-prep-kit.md"
    with pytest.raises(ValueError):
        labkit.export_prep_kit(JOB.key, s, t, PROFILE, tmp_path / "not-a-lab")


def test_cli(setup, monkeypatch):
    s, t, lab, _ = setup
    monkeypatch.setattr(cli, "_ctx", lambda: (s, t))
    monkeypatch.setattr(cli, "_profile", lambda s: PROFILE)
    out = CliRunner().invoke(cli.app, ["prep-kit", JOB.key, "--lab", str(lab)])
    assert out.exit_code == 0, out.output
    assert "mock interview me for this role" in out.output


def test_a_hand_built_kit_is_never_replaced(setup):
    s, t, lab, _ = setup
    mine = lab / "topics/interview-prep/acme-ai-senior-machine-learning-engineer-prep-kit.md"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text("# My own prep kit\nhand-written")
    out, notes = labkit.export_prep_kit(JOB.key, s, t, PROFILE, lab, force=True)
    assert mine.read_text() == "# My own prep kit\nhand-written"
    assert out.name == "acme-ai-senior-machine-learning-engineer-jobpilot-prep-kit.md"
    assert any("kept your own" in n for n in notes)
    assert "jobpilot-prep-kit.md" in (lab / "TRAINING.md").read_text()

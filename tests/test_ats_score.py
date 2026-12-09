"""ATS match score: scored like common resume match checkers, raised only with what the profile supports."""
from pathlib import Path

from jobpilot import ats_score, tailor
from jobpilot.config import Settings
from jobpilot.models import Job, Profile

DESC = """Senior Machine Learning Engineer (Remote, US)
We're looking for a Senior Machine Learning Engineer to build retrieval-augmented generation (RAG) and agentic AI
features. You'll design evaluation pipelines, deploy models on Google Cloud with Docker and Kubernetes, and work
with customers in discovery workshops.
Requirements: 7+ years of experience. Strong Python and SQL. Experience with LangGraph, MCP, embeddings and
vector search. Experience with Kubernetes and Terraform. Excellent communication and stakeholder management.
Bachelor's degree in Computer Science or equivalent. Nice to have: PyTorch, Kafka, MLOps, Next.js, C++."""
JOB = Job(source="greenhouse", external_id="acme/1", company="Acme", title="Senior Machine Learning Engineer (Remote)",
          url="https://example.com/1", description=DESC)
PROFILE = Profile(
    name="Alex Rivera", email="alex@example.com", phone="(555) 555-0100", location="Columbus, OH",
    linkedin="linkedin.com/in/example",
    skills=["Python", "SQL", "LangGraph", "MCP", "Docker", "Terraform", "Kubernetes", "embeddings", "vector search",
            "PyTorch", "Kafka", "MLOps", "Google Cloud", "stakeholder management"],
    experience=[{"title": "Senior Machine Learning Engineer", "company": "Northwind Analytics", "start": "Mar 2014",
                 "end": "Present", "bullets": ["Built a RAG support assistant with LangGraph and MCP tools."]}],
    education=[{"degree": "M.S. Computer Science", "school": "Example State University"}])
BEFORE = (Path(__file__).parent / "fixtures" / "sample_resume_before.md").read_text()

AFTER = """# Alex Rivera
Columbus, OH | (555) 555-0100 | alex@example.com | linkedin.com/in/example

**Senior Machine Learning Engineer | Retrieval-augmented generation (RAG), agentic AI, Google Cloud**

## SUMMARY
Senior machine learning engineer with 12 years of experience shipping retrieval-augmented generation and agentic
AI on Google Cloud with Python, Kubernetes and Docker. Leads discovery with customers and stakeholder management
from first workshop to production, with clear communication throughout.

## EXPERIENCE
**Northwind Analytics** | Columbus, OH | Mar 2019 – Present
*Senior Machine Learning Engineer*
- Built a retrieval-augmented support assistant in Python with LangGraph and MCP tools over embeddings and vector search, cutting average handle time by 18% across 300 agents.
- Designed the evaluation pipeline for every model release, catching 12 regressions before launch in 2025.
- Deployed models on Google Cloud with Docker and Kubernetes, managed with Terraform, reducing inference cost by 35%.
- Ran discovery workshops and stakeholder management with logistics customers, prioritizing 6 ML use cases.
- Trained ranking models in PyTorch and streamed features through Kafka with MLOps release checks, lifting conversion 4%.

**Contoso Insurance** | Dayton, OH | Jun 2014 – Feb 2019
*Data Engineer*
- Built the claims data warehouse and nightly pipelines in Python and SQL on AWS, used by 40 analysts.
- Maintained Terraform modules and Docker images for the analytics platform, cutting deploy time from 2 days to 2 hours.
- Partnered with actuaries to productionize 3 pricing models.

## SKILLS
- **ML and AI:** retrieval-augmented generation (RAG), agentic AI, embeddings, vector search, evaluation, PyTorch, MLOps
- **Platforms:** Google Cloud, Kubernetes, Docker, Terraform, Kafka, LangGraph, MCP
- **Languages:** Python, SQL

## EDUCATION
- **M.S. Computer Science**, Example State University
- **B.S. Mathematics**, Example State University
"""


def test_keywords_from_the_posting():
    kws = {k.term.lower(): k for k in ats_score.job_keywords(DESC, JOB.title)}
    assert {"python", "sql", "kubernetes", "langgraph", "terraform", "pytorch", "next.js", "c++"} <= set(kws)
    assert kws["kubernetes"].in_job == 2                                  # repeated in the posting
    assert "retrieval-augmented generation" in kws and "rag" not in kws   # one keyword per acronym pair
    assert "model context protocol" in kws or "mcp" in kws
    assert kws["communication"].kind == "soft"
    assert "learning" not in kws                                          # part of "machine learning"


def test_before_scores_low_with_a_truthful_ceiling():
    r = ats_score.score(BEFORE, JOB, PROFILE)
    assert r.score < 90
    assert {"next.js", "c++"} <= {t.lower() for t in r.missing_unsupported}     # gaps: never counted as fixable
    assert "kubernetes" in [t.lower() for t in r.missing_supported]
    assert 90 <= r.ceiling < 100
    assert any("Kubernetes" in f or "kubernetes" in f for f in r.fixes)


def test_after_reaches_the_band_without_the_gaps():
    r = ats_score.score(AFTER, JOB, PROFILE)
    assert 90 <= r.score <= r.ceiling, ats_score.report_markdown(r)
    assert "next.js" not in AFTER.lower() and "c++" not in AFTER.lower()
    assert r.in_band


def test_stuffing_is_penalized():
    stuffed = AFTER + "\n" + "Kubernetes Kubernetes Kubernetes Kubernetes Kubernetes Kubernetes Kubernetes\n"
    r = ats_score.score(stuffed, JOB, PROFILE)
    assert any(o.lower().startswith("kubernetes") for o in r.overused)
    assert r.score < ats_score.score(AFTER, JOB, PROFILE).score


def test_parse_problems_cost_points():
    tabled = AFTER.replace("## SKILLS", "| Skill | Years |\n|---|---|\n| Python | 12 |\n\n## SKILLS")
    no_contact = "\n".join(AFTER.splitlines()[0:1] + AFTER.splitlines()[2:])
    base = ats_score.score(AFTER, JOB, PROFILE).score
    assert ats_score.score(tabled, JOB, PROFILE).score < base
    assert ats_score.score(no_contact, JOB, PROFILE).score < base


def test_optimize_adds_only_supported_keywords_and_stops_in_band(monkeypatch):
    calls = []

    def fake(model, system, user, schema, **kw):
        calls.append(user)
        assert '"next.js"' in user.lower() and "<do_not_add>" in user             # gaps are named as off-limits
        assert "kubernetes" in user.split("<add_keywords>")[1].split("</add_keywords>")[0].lower()
        return schema(resume_markdown=AFTER)
    monkeypatch.setattr(tailor.llm, "structured", fake)
    md, rep, passes = tailor.optimize_ats(BEFORE, JOB, PROFILE, Settings(), [])
    assert md == AFTER and rep.score >= 90 and passes == 1                      # stopped once in the band


def test_optimize_keeps_the_better_version(monkeypatch):
    monkeypatch.setattr(tailor.llm, "structured",
                        lambda *a, **k: a[3](resume_markdown="# Alex Rivera\nshort and worse"))
    md, rep, passes = tailor.optimize_ats(BEFORE, JOB, PROFILE, Settings(), [])
    assert md == BEFORE and passes == 1


def test_optimize_off_or_already_in_band(monkeypatch):
    monkeypatch.setattr(tailor.llm, "structured", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call")))
    s = Settings(); s.tailoring.ats_optimize = False
    assert tailor.optimize_ats(BEFORE, JOB, PROFILE, s, [])[2] == 0
    assert tailor.optimize_ats(AFTER, JOB, PROFILE, Settings(), [])[2] == 0


def test_report_markdown_and_cli(tmp_path, monkeypatch):
    md = ats_score.report_markdown(ats_score.score(BEFORE, JOB, PROFILE))
    assert "## ATS match" in md and "| Hard skills |" in md and "Not in your profile" in md
    from typer.testing import CliRunner
    from jobpilot import cli
    from jobpilot.db import Tracker
    t = Tracker(tmp_path / "t.db"); t.upsert_job(JOB)
    monkeypatch.setattr(cli, "_ctx", lambda: (Settings(), t))
    monkeypatch.setattr(cli, "_profile", lambda s: PROFILE)
    f = tmp_path / "r.md"; f.write_text(AFTER)
    out = CliRunner().invoke(cli.app, ["ats-score", JOB.key, "--resume", str(f)])
    assert out.exit_code == 0, out.output
    assert "ATS match" in out.output and "Hard skills" in out.output

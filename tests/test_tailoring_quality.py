import os
from pathlib import Path

import httpx
import pytest

from jobpilot import quality, tailor
from jobpilot.config import Settings
from jobpilot.db import Tracker
from jobpilot.models import Job, Profile, Status, TailoredPacket

PROFILE = Profile(
    name="Alex Rivera", email="m@example.com", phone="(555) 555-0100", location="Columbus, OH",
    skills=["Python", "MCP", "RAG", "Terraform"],
    experience=[{"title": "Senior ML Engineer", "company": "Northwind Analytics", "start": "Mar 2019", "end": "Present",
                 "bullets": ["Led Contoso agentic AI platform from POC to production on Amazon Bedrock."]}])

GOOD = """# Alex Rivera
Columbus, OH | (555) 555-0100 | m@example.com

**Principal AI Architect | Agentic AI and RAG in production**

## SUMMARY
Principal architect who takes agentic AI from prototype to production in regulated insurance: led the Contoso
platform to a production release with MCP tools, RAG and evaluation.

## EXPERIENCE
**Northwind Analytics** | Columbus, OH | Mar 2019 – Present
*Senior ML Engineer*
- Led the Contoso agentic AI platform from POC to production release on Amazon Bedrock with RAG.
- Built custom MCP tool integrations in Python and Terraform modules for deployment.

## SKILLS
- **AI:** MCP, RAG, Amazon Bedrock
- **Languages:** Python, Java, C#

## EDUCATION
- **M.S. Computer Science**, Example State University
"""

REQS = [
    {"requirement": "Production agentic AI", "priority": "must", "keywords": ["production", "agentic"], "status": "covered"},
    {"requirement": "MCP integrations", "priority": "must", "keywords": ["MCP"], "status": "covered"},
    {"requirement": "Kubernetes operations", "priority": "must", "keywords": ["Kubernetes"], "status": "gap"},
    {"requirement": "Customer workshops", "priority": "must", "keywords": ["workshops"], "status": "partial"},
]


# ---------- deterministic checks -------------------------------------------------------
def test_format_flags_tables_icons_and_missing_sections():
    bad = "# Me\n| Skill | Years |\n|---|---|\n| Python | 10 |\n\n## Work\n- 🚀 shipped"
    w = " ".join(quality.format_warnings(bad))
    assert "table" in w and "emoji" in w and "'Summary'" in w and "'Education'" in w
    assert quality.format_warnings(GOOD) == []


def test_top_third_gaps_and_summary_length():
    assert quality.top_third_gaps(GOOD, REQS) == ["Customer workshops"]          # gap requirements are skipped
    assert quality.summary_words(GOOD) < 40


def test_unbacked_skills_only_named_tech():
    assert quality.unbacked_skills(GOOD) == ["Java", "C#"]


def test_ai_phrases():
    hits = quality.ai_phrase_hits("I am writing to express my passion. I'm a results-driven, detail-oriented leader "
                                  "who will leverage cutting-edge tools.")
    assert {"i am writing to express", "results-driven", "detail-oriented", "cutting-edge"} <= set(hits)
    assert quality.ai_phrase_hits("Led the Contoso platform to production.") == []
    assert "my-phrase" in quality.ai_phrase_hits("my-phrase here", extra=["my-phrase"])


def test_run_all_on_sample_resume():
    p = Path(os.path.dirname(__file__)) / "fixtures" / "sample_resume_before.md"
    w = quality.run_all(p.read_text(), "", {}, [], max_summary_words=60)
    joined = " ".join(w)
    assert "summary is 105 words" in joined
    assert "Java" in joined and "GraphQL" in joined and "PostgreSQL" in joined and "Kafka" in joined
    assert "2 of 8 experience bullets" in joined


def test_ats_readback(tmp_path):
    f = tailor.render_docx(GOOD + "\n🚀", tmp_path / "r.docx")
    assert quality.ats_readback_warnings(f, PROFILE) == []
    assert "🚀" not in quality.docx_text(f)
    missing = Profile(**{**PROFILE.model_dump(), "email": "other@example.com"})
    assert any("email" in w for w in quality.ats_readback_warnings(f, missing))


# ---------- the tailoring flow --------------------------------------------------------
def fake_llm(calls, draft_resume=GOOD, cover="Plain letter about Contoso.", ai_phrases=False):
    def structured(model, system, user, schema, **kw):
        calls.append((schema.__name__, user))
        name = schema.__name__
        if name == "_EvidenceMap":
            return schema.model_validate({"requirements": [
                {**r, "evidence": [{"source": "Northwind: Contoso", "action": "Led platform to production",
                                    "outcome": "", "verification": "released to production"}]
                 if r["status"] != "gap" else []} for r in REQS],
                "profile_suggestions": ["Contoso: add a measurable outcome if you can verify it"]})
        if name == "_Draft":
            c = cover + (" I am thrilled to leverage cutting-edge AI." if ai_phrases else "")
            return schema(resume_markdown=draft_resume, cover_letter=c, form_answers={"Why us?": "Because MCP."})
        if name == "_AtsRevision":                                     # ATS pass: no better version
            return schema(resume_markdown=user.split("<resume>\n")[1].split("\n</resume>")[0])
        if name == "_Revision" and "<flagged_claims>" in user:          # claim repair: keep the draft
            import json
            d = json.loads(user.split("<draft>\n")[1].split("\n</draft>")[0])
            return schema(**d)
        if name == "_Revision":
            assert "thrilled" in user
            return schema(resume_markdown=draft_resume, cover_letter=cover, form_answers={"Why us?": "Because MCP."})
        if name == "_Check":
            # the checker sees the posting (employer facts are allowed) and the top requirements to judge by meaning
            assert "<job company='Glean'" in user and "Customer workshops" in user
            assert "Kubernetes operations" not in user.split("<top_requirements>")[1].split("</top_requirements>")[0]
            return schema(top_third_missing=["Customer workshops"], unsupported_claims=[], inflated_metrics=["'20+ clients' vs profile '20 clients'"],
                          unbacked_skills=["Java"])
        raise AssertionError(name)
    return structured


JOB = Job(source="greenhouse", external_id="glean/1", company="Glean", title="Resident Solutions Architect", url="u",
          description="We need production agentic AI, MCP, Kubernetes and customer workshops.", ats="greenhouse")


def test_tailor_builds_from_evidence_map_and_checks(monkeypatch):
    calls = []
    monkeypatch.setattr(tailor.llm, "structured", fake_llm(calls))
    s = Settings(); s.tailoring.auto_fix_claims = False
    p = tailor.tailor(JOB, PROFILE, s)
    assert [c[0] for c in calls if c[0] != "_AtsRevision"] == ["_EvidenceMap", "_Draft", "_Check"]          # no style pass needed
    assert "<evidence_map>" in calls[1][1] and "Kubernetes operations" in calls[1][1]
    assert p.unsupported_claims == ["inflated metric: '20+ clients' vs profile '20 clients'"]   # blocks approval
    joined = " ".join(p.warnings)
    assert "Kubernetes operations" in joined                      # must-have gap named
    assert "Customer workshops" in joined                         # missing from the top third
    assert "Java" in joined and "C#" in joined
    assert p.profile_suggestions and p.evidence_map[0]["evidence"][0]["verification"] == "released to production"


def test_style_pass_runs_only_when_phrases_found(monkeypatch):
    calls = []
    monkeypatch.setattr(tailor.llm, "structured", fake_llm(calls, ai_phrases=True))
    s0 = Settings(); s0.tailoring.auto_fix_claims = False
    p = tailor.tailor(JOB, PROFILE, s0)
    assert [c[0] for c in calls if c[0] != "_AtsRevision"] == ["_EvidenceMap", "_Draft", "_Revision", "_Check"]
    assert "thrilled" not in p.cover_letter
    s = Settings(); s.tailoring.auto_revise_style = False; s.tailoring.auto_fix_claims = False
    calls.clear()
    monkeypatch.setattr(tailor.llm, "structured", fake_llm(calls, ai_phrases=True))
    p = tailor.tailor(JOB, PROFILE, s)
    assert "_Revision" not in [c[0] for c in calls if c[0] != "_AtsRevision"] and any("stock AI text" in w for w in p.warnings)


def test_build_packet_writes_evidence_map_and_keeps_hash_stable(tmp_path, monkeypatch):
    from jobpilot import liveness
    calls = []
    monkeypatch.setattr(tailor.llm, "structured", fake_llm(calls))
    monkeypatch.setattr(liveness, "ensure_open", lambda *a, **k: (True, "open"))
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(JOB); t.set_status(JOB.key, Status.SHORTLISTED)
    s = Settings(data_dir=tmp_path)
    pid, packet, f = tailor.build_packet(JOB.key, s, t, PROFILE)
    em = (f.parent / "evidence_map.md").read_text()
    assert "✗ Kubernetes operations" in em and "released to production" in em and "only if true" in em
    _, stored, _, h = t.latest_packet(JOB.key)
    assert stored.evidence_map and stored.warnings
    bare = TailoredPacket(resume_markdown=stored.resume_markdown, cover_letter=stored.cover_letter,
                          form_answers=stored.form_answers)
    assert bare.content_hash(f.read_bytes()) == h          # review aids never change what you approve


# ---------- stories + interview prep ---------------------------------------------------
def test_stories_built_once_and_prep_uses_resume_terms(tmp_path, monkeypatch):
    from jobpilot import prep
    calls = []

    def structured(model, system, user, schema, **kw):
        calls.append(schema.__name__)
        if schema.__name__ == "StoryLibrary":
            return schema.model_validate({"stories": [
                {"title": "Contoso to production", "source": "Northwind", "situation": "s", "task": "t",
                 "action": "Led it", "result": "", "skills": ["MCP"], "themes": ["delivery"],
                 "missing": "Can you quantify adoption?"}]})
        assert "<resume>" in user and "Contoso agentic AI platform" in user
        return schema.model_validate({
            "say_it_the_same_way": ["Contoso agentic AI platform", "Amazon Bedrock"],
            "verification_questions": [{"claim": "MCP", "question": "Walk me through an MCP tool you built.",
                                        "story": "Contoso to production", "outline": ["S", "A", "R"],
                                        "proof": "production release"}],
            "behavioral": [{"theme": "stakeholders", "question": "Tell me about a hard stakeholder.",
                            "story": "Contoso to production"}],
            "gaps": [{"requirement": "Kubernetes", "honest_answer": "I've run containers on AWS; I'd ramp up."}],
            "opening_pitch": "I take agentic AI to production."})
    monkeypatch.setattr(prep.llm, "structured", structured)
    s = Settings(data_dir=tmp_path)
    lib, created = prep.build_stories(PROFILE, s)
    assert created and s.stories_path.exists()
    assert prep.stories_needing_results(lib) == ["Contoso to production: Can you quantify adoption?"]
    _, created_again = prep.build_stories(PROFILE, s)
    assert not created_again                                        # your edits are kept

    t = Tracker(tmp_path / "t.db")
    t.upsert_job(JOB); t.set_status(JOB.key, Status.SHORTLISTED)
    rf = tmp_path / "applications" / "x" / "r.docx"; rf.parent.mkdir(parents=True); rf.write_bytes(b"x")
    pk = TailoredPacket(resume_markdown=GOOD.replace("the Contoso agentic", "the Contoso agentic AI platform"),
                        cover_letter="c", evidence_map=REQS)
    t.save_packet(JOB.key, pk, str(rf), pk.content_hash(b"x"))
    out = prep.interview_prep(JOB.key, s, t, PROFILE)
    md = out.read_text()
    assert out.name == "interview_prep.md" and calls.count("StoryLibrary") == 1
    assert "## Say it the same way" in md and "Walk me through an MCP tool" in md and "no visual cues" in md


# ---------- consistency ----------------------------------------------------------------
def test_consistency_reads_saved_files_and_github(tmp_path, monkeypatch):
    from jobpilot import consistency
    pub = tmp_path / "public"; pub.mkdir()
    (pub / "linkedin.txt").write_text("Alex Rivera\nSenior Architect at Northwind, 2018 - present")
    (pub / "notes.bin").write_bytes(b"\x00")

    def api(req):
        u = str(req.url)
        if u.endswith("/repos?sort=pushed&per_page=30&type=owner"):
            return httpx.Response(200, json=[{"name": "support-assistant", "description": "support RAG", "language": "Python",
                                              "topics": ["llm"], "fork": False, "pushed_at": "2026-10-01"},
                                             {"name": "forked", "fork": True}])
        if u.endswith("/repos/example-user/support-assistant/readme"):
            return httpx.Response(200, text="# Support assistant\nRAG with LangGraph and MCP tools.")
        return httpx.Response(404)
    real_client = httpx.Client
    monkeypatch.setattr(consistency.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(api)))
    seen = []

    def structured(model, system, user, schema, **kw):
        seen.append(user)
        return schema.model_validate({"mismatches": [{"topic": "Northwind title", "profile_says": "Senior ML Engineer, Mar 2019",
                                                      "source_says": "Senior Architect, 2018", "source": "linkedin.txt",
                                                      "severity": "high", "fix": "Update LinkedIn experience"}],
                                      "unverifiable": ["Java: no public repo uses it"], "consistent": ["PhD"]})
    monkeypatch.setattr(consistency.llm, "structured", structured)
    s = Settings(data_dir=tmp_path); s.tailoring.public_dir = pub
    prof = Profile(**{**PROFILE.model_dump(), "github": "https://github.com/example-user"})
    out = consistency.check(s, prof, log=lambda *_: None)
    assert "linkedin.txt" in seen[0] and "github.com/example-user/support-assistant" in seen[0] and "RAG with LangGraph" in seen[0]
    assert "forked" not in seen[0] and "notes.bin" not in seen[0]
    md = out.read_text()
    assert "[high] Northwind title" in md and "Java: no public repo" in md


def test_consistency_with_nothing_to_compare(tmp_path):
    from jobpilot import consistency
    s = Settings(data_dir=tmp_path); s.tailoring.public_dir = tmp_path / "none"
    with pytest.raises(FileNotFoundError, match="Save to PDF"):
        consistency.check(s, PROFILE, use_github=False, log=lambda *_: None)


def test_github_user_parsing():
    from jobpilot.consistency import github_user
    mk = lambda g: Profile(name="x", github=g)
    assert github_user(mk("https://github.com/example-user")) == "example-user"
    assert github_user(mk("example-user")) == "example-user"
    assert github_user(mk("")) is None


def test_flagged_claims_get_one_repair_round_then_recheck(monkeypatch):
    calls = []
    monkeypatch.setattr(tailor.llm, "structured", fake_llm(calls))
    p = tailor.tailor(JOB, PROFILE, Settings())
    assert [c[0] for c in calls if c[0] != "_AtsRevision"] == ["_EvidenceMap", "_Draft", "_Check", "_Revision", "_Check"]
    fixer = [c for c in calls if c[0] == "_Revision"][0][1]
    assert "20+ clients" in fixer and "<profile>" in fixer                   # the fixer sees the findings
    assert p.unsupported_claims                       # the fake checker still flags it, so it still blocks


def test_project_repos_and_fetch_include_org_repos():
    import httpx
    from jobpilot.consistency import fetch_github, project_repos
    prof = Profile(name="M", github="https://github.com/example-user", projects=[
        {"name": "eval-kit", "url": "https://github.com/example-org/eval-kit"},
        {"name": "support-assistant", "url": "https://github.com/example-user/support-assistant/", "package": "pypi.org/project/support-assistant"}])
    assert project_repos(prof) == ["example-org/eval-kit", "example-user/support-assistant"]

    def handler(req: httpx.Request):
        p = req.url.path
        if p.endswith("/readme"):
            return httpx.Response(200, text="# README for " + p.split("/")[3])
        if p == "/users/example-user/repos":
            return httpx.Response(200, json=[{"name": "support-assistant", "full_name": "example-user/support-assistant"},
                                             {"name": "other", "full_name": "example-user/other"},
                                             {"name": "fork", "full_name": "example-user/fork", "fork": True}])
        owner, name = p.split("/")[2:4]
        return httpx.Response(200, json={"name": name, "full_name": f"{owner}/{name}", "description": "d",
                                         "license": {"spdx_id": "Apache-2.0"}})
    out = fetch_github("example-user", httpx.Client(transport=httpx.MockTransport(handler)),
                       extra=project_repos(prof))
    labels = [l for l, _ in out]
    assert labels == ["github.com/example-org/eval-kit", "github.com/example-user/support-assistant", "github.com/example-user/other"]
    assert "Apache-2.0" in out[1][1] and "README for support-assistant" in out[1][1]


def test_projects_reach_the_drafting_prompt(monkeypatch):
    calls = []
    monkeypatch.setattr(tailor.llm, "structured", fake_llm(calls))
    prof = PROFILE.model_copy(update={"projects": [{"name": "support-assistant", "url": "https://github.com/example-user/support-assistant"}]})
    s = Settings(); s.tailoring.auto_fix_claims = False
    tailor.tailor(JOB, prof, s)
    assert "github.com/example-user/support-assistant" in calls[1][1]
    assert "link written out as plain text" in tailor.TAILOR_SYSTEM

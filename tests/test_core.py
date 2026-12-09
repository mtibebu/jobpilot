import json
from pathlib import Path

import httpx
import pytest

from jobpilot import approval
from jobpilot.config import Settings, Preferences
from jobpilot.db import Tracker, TransitionError
from jobpilot.matching import apply_preferences, prefilter
from jobpilot.models import NEEDS_INPUT, Job, MatchResult, Profile, Status, TailoredPacket
from jobpilot.sources import ats


# ---------- ATS parsers -------------------------------------------------------
def mock(payload):
    return httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload)))


def test_greenhouse_parse():
    payload = {"jobs": [{"id": 123, "title": "Applied AI Architect", "absolute_url": "https://job-boards.greenhouse.io/x/jobs/123",
                         "location": {"name": "Remote - US"}, "updated_at": "2026-11-01",
                         "content": "&lt;p&gt;Build agents. Base $250,000 - $320,000 USD&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;"}]}
    [j] = ats.fetch_greenhouse("x", "X", mock(payload))
    assert j.key == "greenhouse:x/123" and j.remote is True
    assert "Build agents" in j.description and "• Python" in j.description and "<" not in j.description
    assert j.salary.startswith("$250,000")


def test_lever_parse():
    payload = [{"id": "abc", "text": "FDE", "hostedUrl": "https://jobs.lever.co/p/abc", "categories": {"location": "DC"},
                "descriptionPlain": "Deploy LLMs", "lists": [{"text": "Requirements", "content": "<li>RAG</li>"}],
                "createdAt": 1762000000000, "workplaceType": "hybrid",
                "salaryRange": {"currency": "USD", "min": 210000, "max": 260000, "interval": "per-year-salary"}}]
    [j] = ats.fetch_lever("p", "P", mock(payload))
    assert j.apply_url.endswith("/apply") and "RAG" in j.description and "210000" in j.salary


def test_ashby_parse_skips_unlisted():
    payload = {"jobs": [
        {"id": "1", "title": "A", "jobUrl": "https://jobs.ashbyhq.com/o/1", "isRemote": True, "descriptionPlain": "d",
         "compensation": {"compensationTierSummary": "$220K – $300K • Offers Equity"}},
        {"id": "2", "title": "B", "jobUrl": "u", "isListed": False}]}
    jobs = ats.fetch_ashby("o", "O", mock(payload))
    assert [j.title for j in jobs] == ["A"] and jobs[0].remote is True and "$220K" in jobs[0].salary


@pytest.mark.parametrize("url,expected", [
    ("https://job-boards.greenhouse.io/anthropic/jobs/4567890", ("greenhouse", "anthropic", "4567890")),
    ("https://boards.greenhouse.io/embed/job_app?for=databricks&token=777", ("greenhouse", "databricks", "777")),
    ("https://jobs.lever.co/palantir/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b/apply",
     ("lever", "palantir", "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b")),
    ("https://jobs.ashbyhq.com/openai/11111111-2222-3333-4444-555555555555",
     ("ashby", "openai", "11111111-2222-3333-4444-555555555555")),
    ("https://www.linkedin.com/jobs/view/123", None),
])
def test_resolve_ats_url(url, expected):
    assert ats.resolve_ats_url(url) == expected


# ---------- matching & preferences -------------------------------------------
PROFILE = Profile(name="Test Person", skills=["Python", "AWS", "LLM agents", "RAG", "Kubernetes"])


def job(**kw):
    base = dict(source="greenhouse", external_id="x/1", company="Acme AI", title="Applied AI Architect",
                url="u", description="We need Python, AWS, RAG and LLM agents.")
    base.update(kw)
    return Job(**base)


def test_prefilter_overlap_and_exclusions():
    s = Settings()
    s.targets.roles = ["Applied AI Architect"]
    s.targets.exclude_keywords = ["clearance required"]
    ov, why = prefilter(job(), PROFILE, s)
    assert why is None and ov >= 0.8
    assert prefilter(job(company="Deloitte"), PROFILE, s)[1] == "consulting firm"
    assert prefilter(job(company="Acme Consulting Group"), PROFILE, s)[1] == "consulting firm"
    assert prefilter(job(description="TS/SCI clearance required"), PROFILE, s)[1].startswith("excluded")


def mr(**kw):
    base = dict(score=80, matched_skills=[], missing_skills=[], seniority_fit="good", rationale="")
    base.update(kw)
    return MatchResult(**base)


def test_preferences_raise_and_lower_rank():
    p = Preferences()
    best = apply_preferences(mr(company_type="ai_lab", industry="high_tech", base_max_usd=300000, equity="rsus"), p)
    assert best.final_rank == 80 + 8 + 5 + 6 + 4
    low = apply_preferences(mr(company_type="enterprise", industry="retail", base_max_usd=150000), p)
    assert low.final_rank == 80 - 6
    unknown = apply_preferences(mr(), p)
    assert unknown.final_rank == 80 and "pay not posted" in unknown.preference_notes


# ---------- tracker + approval gate -----------------------------------------
@pytest.fixture
def setup(tmp_path):
    t = Tracker(tmp_path / "t.db")
    j = job()
    t.upsert_job(j)
    t.set_status(j.key, Status.SHORTLISTED)
    resume = tmp_path / "resume.docx"
    resume.write_bytes(b"resume-bytes")
    packet = TailoredPacket(resume_markdown="# Me", cover_letter="Hi",
                            field_plan=[{"label": "Name", "selector": "#n", "kind": "text", "required": True,
                                         "options": [], "value": "Test Person"}])
    h = packet.content_hash(resume.read_bytes())
    t.save_packet(j.key, packet, str(resume), h)
    t.set_status(j.key, Status.TAILORED)
    return t, j.key, resume, h


def test_illegal_transition_refused(setup):
    t, key, *_ = setup
    with pytest.raises(TransitionError):
        t.set_status(key, Status.SUBMITTED)


def test_cannot_submit_without_approval(setup):
    t, key, *_ = setup
    approval.request(t, key)
    with pytest.raises(approval.ApprovalError, match="not approved"):
        approval.authorize_submission(t, key)


def test_approval_must_match_reviewed_hash(setup):
    t, key, _, h = setup
    approval.request(t, key)
    with pytest.raises(approval.ApprovalError, match="changed after you reviewed"):
        approval.approve(t, key, "0" * 64)
    approval.approve(t, key, h)
    aid, packet, _ = approval.authorize_submission(t, key)
    assert packet.cover_letter == "Hi"


def test_tampered_file_blocks_submission(setup):
    t, key, resume, h = setup
    approval.request(t, key)
    approval.approve(t, key, h)
    resume.write_bytes(b"swapped after approval")
    with pytest.raises(approval.ApprovalError, match="changed on disk"):
        approval.authorize_submission(t, key)


def test_new_packet_invalidates_old_approval(setup):
    t, key, resume, h = setup
    approval.request(t, key)
    approval.approve(t, key, h)
    p2 = TailoredPacket(resume_markdown="# Me v2", cover_letter="Hi again")
    t.save_packet(key, p2, str(resume), p2.content_hash(resume.read_bytes()))
    with pytest.raises(approval.ApprovalError, match="no unused human approval"):
        approval.authorize_submission(t, key)


def test_approval_is_single_use(setup):
    t, key, _, h = setup
    approval.request(t, key)
    approval.approve(t, key, h)
    aid, _, _ = approval.authorize_submission(t, key)
    t.consume_approval(aid)
    t.set_status(key, Status.SUBMITTED)
    with pytest.raises(approval.ApprovalError):
        approval.authorize_submission(t, key)
    with pytest.raises(RuntimeError):
        t.consume_approval(aid)


def test_blockers_prevent_approval(tmp_path, setup):
    t, key, resume, _ = setup
    p = TailoredPacket(resume_markdown="# Me", cover_letter="Hi", unsupported_claims=["Led a 500-person org"],
                       field_plan=[{"label": "Visa sponsorship?", "selector": "#v", "kind": "select", "required": True,
                                    "options": ["Yes", "No"], "value": NEEDS_INPUT}])
    h = p.content_hash(resume.read_bytes())
    t.save_packet(key, p, str(resume), h)
    approval.request(t, key)
    with pytest.raises(approval.ApprovalError) as e:
        approval.approve(t, key, h)
    assert "500-person" in str(e.value) and "Visa sponsorship" in str(e.value)


def test_form_sanitizer_declines_eeo_and_flags_unknowns():
    from jobpilot.submit.forms import _sanitize
    fields = [
        {"selector": "#g", "label": "Gender", "kind": "select", "required": False,
         "options": ["Male", "Female", "Decline to self-identify"]},
        {"selector": "#auth", "label": "Are you authorized to work in the US?", "kind": "select", "required": True,
         "options": ["Yes", "No"]},
        {"selector": "#why", "label": "Why Acme?", "kind": "textarea", "required": True, "options": []},
    ]
    plan = [{"selector": "#g", "value": "Male"}, {"selector": "#auth", "value": "Maybe"},
            {"selector": "#why", "value": "Because agents."}]
    out = {f["selector"]: f["value"] for f in _sanitize(fields, plan)}
    assert out == {"#g": "Decline to self-identify", "#auth": NEEDS_INPUT, "#why": "Because agents."}


def test_dashboard_requires_token_and_hash(setup):
    from fastapi.testclient import TestClient
    from jobpilot.web.app import create_app
    t, key, _, h = setup
    c = TestClient(create_app(Settings(), t))
    assert c.get("/").status_code == 200
    page = c.get("/job", params={"key": key})
    assert page.status_code == 200 and "Approve this exact packet" in page.text
    assert c.post("/approve", data={"key": key, "content_hash": h, "token": "nope"}).status_code == 403
    token = page.text.split('name="token" value="')[1].split('"')[0]
    r = c.post("/approve", data={"key": key, "content_hash": h, "token": token}, follow_redirects=False)
    assert r.status_code == 303 and t.get_job(key)[1] == Status.APPROVED


def test_resume_variant_routing(tmp_path):
    from jobpilot.config import ResumeVariant
    from jobpilot.tailor import pick_variant
    s = Settings(resume_variants=[
        ResumeVariant(name="arch", path=tmp_path / "a.docx", keywords=["architect", "solutions"]),
        ResumeVariant(name="fde", path=tmp_path / "f.docx", keywords=["forward deployed", "engineer"])])
    assert pick_variant(job(title="Forward Deployed Engineer, Federal"), s).name == "fde"
    assert pick_variant(job(title="Applied AI Architect"), s).name == "arch"
    assert pick_variant(job(title="Product Manager"), s).name == "arch"      # default = first


def test_match_reports_progress_per_job(tmp_path, monkeypatch):
    from jobpilot import matching
    t = Tracker(tmp_path / "t.db")
    for i in range(3):
        t.upsert_job(job(external_id=f"x/{i}", company=f"Co{i}"))
    s = Settings()
    s.targets.roles = ["Applied AI Architect"]
    monkeypatch.setattr(matching, "score_job", lambda j, p, st: apply_preferences(
        mr(score=85 if j.company != "Co1" else 40, company_type="ai_lab"), st.targets.preferences))
    logs = []
    counts = matching.run_matching(s, t, PROFILE, log=logs.append)
    assert counts["shortlisted"] == 2 and counts["scored"] == 3
    lines = [l for l in logs if l.strip().startswith("[")]
    assert len(lines) == 3 and lines[-1].strip().startswith("[3/3]")
    assert any("SHORTLISTED" in l for l in lines) and any("below shortlist" in l for l in lines)
    assert any("scoring 3 jobs" in l for l in logs)

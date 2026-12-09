"""Dropping a job you won't pursue: it leaves the shortlist for good, and reposts stay out."""
import pytest
from fastapi.testclient import TestClient

from jobpilot.config import Settings
from jobpilot.db import TransitionError, Tracker
from jobpilot.models import Job, Profile, Status, role_signature
from jobpilot import matching


def _job(i, title="Resident Solutions Architect", company="Glean"):
    return Job(source="greenhouse", external_id=f"gleanwork/{i}", company=company, title=title, url=f"u{i}",
               description="Agentic AI, MCP, Python. Remote US.", ats="greenhouse", location="Remote - US")


@pytest.fixture
def t(tmp_path):
    return Tracker(tmp_path / "db.sqlite")


def test_role_signature_ignores_location_and_punctuation():
    assert role_signature("Glean", "Resident Solutions Architect - Remote, US") == \
        role_signature("glean", "Resident Solutions Architect (Washington, DC)")
    assert role_signature("Glean", "Resident Solutions Architect") != role_signature("Glean", "Solutions Engineer")


def test_drop_from_any_pre_submit_state_and_revoke_approval(t):
    j = _job(1); t.upsert_job(j)
    t.set_status(j.key, Status.SHORTLISTED)
    t.drop(j.key, "needs deep networking")
    _, st = t.get_job(j.key)
    assert st == Status.NOT_PURSUING
    assert t.list_jobs([Status.SHORTLISTED]) == []
    assert t.dropped_roles()[role_signature("Glean", j.title)] == (j.key, "needs deep networking")
    t.upsert_job(j)                                      # rediscovered: stays dropped
    assert t.get_job(j.key)[1] == Status.NOT_PURSUING
    with pytest.raises(TransitionError):
        t.set_status(j.key, Status.TAILORED)
    t.set_status(j.key, Status.SHORTLISTED, "restored")  # explicit undo works


def test_submitted_jobs_cannot_be_dropped(t):
    j = _job(2); t.upsert_job(j)
    for s in (Status.SHORTLISTED, Status.TAILORED, Status.PENDING_APPROVAL, Status.APPROVED, Status.SUBMITTED):
        t.set_status(j.key, s)
    with pytest.raises(TransitionError):
        t.drop(j.key, "x")


def test_match_screens_out_reposts_of_dropped_roles(t, monkeypatch):
    old = _job(3); t.upsert_job(old); t.set_status(old.key, Status.SHORTLISTED); t.drop(old.key, "red flag: on-call")
    repost = _job(4, title="Resident Solutions Architect - Remote, US"); t.upsert_job(repost)
    other = _job(5, title="Solutions Engineer"); t.upsert_job(other)
    monkeypatch.setattr(matching, "prefilter", lambda job, p, s: (0.0, "overlap"))   # keep Claude out of it
    matching.run_matching(Settings(), t, Profile(name="M"), limit=0, log=lambda *a: None)
    assert t.get_job(repost.key)[1] == Status.SCREENED_OUT
    assert "not pursuing: red flag: on-call" in t.events(repost.key)[0]["detail"]
    assert t.get_job(old.key)[1] == Status.NOT_PURSUING


def test_dashboard_not_pursuing_button(t):
    from jobpilot.web.app import create_app
    j = _job(6); t.upsert_job(j); t.set_status(j.key, Status.SHORTLISTED)
    c = TestClient(create_app(Settings(), t))
    page = c.get("/job", params={"key": j.key})
    assert "Not pursuing?" in page.text
    token = page.text.split('name="token" value="')[1].split('"')[0]
    r = c.post("/status", data={"key": j.key, "new": "not_pursuing", "token": token, "note": "on-call heavy"},
               follow_redirects=False)
    assert r.status_code == 303 and t.get_job(j.key)[1] == Status.NOT_PURSUING
    assert j.title not in c.get("/").text.split("Needs review")[0]          # gone from the Shortlist column
    assert "set it to shortlisted below" in c.get("/job", params={"key": j.key}).text


def test_cli_drop_defaults_reason_to_match_flags(t, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from jobpilot import cli
    from jobpilot.models import MatchResult
    j = _job(7); t.upsert_job(j); t.set_status(j.key, Status.SHORTLISTED)
    t.save_match(j.key, 0.5, MatchResult(score=80, matched_skills=["MCP"], missing_skills=["networking"],
                                         seniority_fit="ok", rationale="r", red_flags=["heavy travel"]))
    monkeypatch.setattr(cli, "_ctx", lambda: (Settings(), t))
    out = CliRunner().invoke(cli.app, ["drop", j.key])
    assert out.exit_code == 0, out.output
    assert "heavy travel; gaps: networking" in t.events(j.key)[0]["detail"]
    out = CliRunner().invoke(cli.app, ["restore", j.key])
    assert t.get_job(j.key)[1] == Status.SHORTLISTED

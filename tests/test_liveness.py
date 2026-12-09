import httpx
import pytest

from jobpilot import liveness
from jobpilot.config import Company, Settings
from jobpilot.db import Tracker
from jobpilot.models import Job, Status, TRANSITIONS

RealChecker = liveness.Checker

GH_OPEN, GH_CLOSED = "4717716005", "4000000001"
ASHBY_OPEN, ASHBY_CLOSED = "11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"
LEVER_OPEN, LEVER_CLOSED = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b", "deadbeef-4b5a-6978-8a9b-0c1d2e3f4a5b"


def fake_api(req: httpx.Request) -> httpx.Response:
    u = str(req.url)
    if "boards-api.greenhouse.io/v1/boards/gleanwork/jobs/" in u:
        return httpx.Response(200 if u.rstrip("/").endswith(GH_OPEN) else 404, json={})
    if "boards-api.greenhouse.io/v1/boards/gleanwork/jobs" in u:          # full board
        return httpx.Response(200, json={"jobs": [{"id": int(GH_OPEN), "title": "Resident Solutions Architect",
                                                   "absolute_url": "https://job-boards.greenhouse.io/gleanwork/jobs/1",
                                                   "location": {"name": "Remote - US"}, "content": "x"}]})
    if "api.lever.co/v0/postings/acme/" in u:
        return httpx.Response(200 if LEVER_OPEN in u else 404, json={})
    if "api.ashbyhq.com/posting-api/job-board/openai" in u:
        return httpx.Response(200, json={"jobs": [{"id": ASHBY_OPEN, "title": "A", "jobUrl": "u"}]})
    if "careers.example.com/gone" in u:
        return httpx.Response(404, text="nope")
    if "careers.example.com/filled" in u:
        return httpx.Response(200, text="<h1>Sorry, this position has been filled.</h1>")
    if "careers.example.com/live" in u:
        return httpx.Response(200, text="<h1>Apply now</h1>")
    return httpx.Response(500)


@pytest.fixture
def client():
    return httpx.Client(transport=httpx.MockTransport(fake_api))


def mk(ats, ext, status=Status.SHORTLISTED, url="https://x", source=None, t=None):
    j = Job(source=source or ats or "manual", external_id=ext, company="Co", title=f"T {ext}", url=url, ats=ats)
    t.upsert_job(j)
    if status != Status.DISCOVERED:
        t.set_status(j.key, Status.SHORTLISTED)
        if status == Status.TAILORED:
            t.set_status(j.key, Status.TAILORED)
    return j.key


def test_is_open_per_ats_and_plain_pages(client, tmp_path):
    c = liveness.Checker(client)
    J = lambda ats, ext, url="https://x": Job(source="s", external_id=ext, company="c", title="t", url=url, ats=ats)
    assert c.is_open(J("greenhouse", f"gleanwork/{GH_OPEN}"))[0] is True
    assert c.is_open(J("greenhouse", f"gleanwork/{GH_CLOSED}")) == (False, "removed from the company's Greenhouse board")
    assert c.is_open(J("lever", f"acme/{LEVER_OPEN}"))[0] is True
    assert c.is_open(J("lever", f"acme/{LEVER_CLOSED}"))[0] is False
    assert c.is_open(J("ashby", f"openai/{ASHBY_OPEN}"))[0] is True
    assert c.is_open(J("ashby", f"openai/{ASHBY_CLOSED}"))[0] is False
    assert c.is_open(J(None, "a", "https://careers.example.com/gone"))[0] is False
    assert c.is_open(J(None, "b", "https://careers.example.com/filled"))[0] is False
    assert c.is_open(J(None, "c", "https://careers.example.com/live"))[0] is None       # 200 proves nothing
    assert c.is_open(J("greenhouse", "weird/123", "https://x"))[0] is None              # API error -> unknown


def test_check_tracked_marks_only_definite_closures(client, tmp_path):
    t = Tracker(tmp_path / "t.db")
    k_open = mk("greenhouse", f"gleanwork/{GH_OPEN}", t=t)
    k_gone = mk("greenhouse", f"gleanwork/{GH_CLOSED}", Status.TAILORED, t=t)
    k_unk = mk(None, "c", url="https://careers.example.com/live", t=t)
    logs = []
    c = liveness.check_tracked(t, checker=liveness.Checker(client), log=logs.append)
    assert c == {"open": 1, "closed": 1, "unknown": 1}
    assert t.get_job(k_gone)[1] == Status.CLOSED
    assert t.get_job(k_open)[1] == Status.SHORTLISTED and t.get_job(k_unk)[1] == Status.SHORTLISTED


def test_discover_closes_jobs_missing_from_board_and_reopens_returning_ones(client, tmp_path, monkeypatch):
    from jobpilot import sources
    t = Tracker(tmp_path / "t.db")
    k_live = mk("greenhouse", f"gleanwork/{GH_OPEN}", t=t)
    k_gone = mk("greenhouse", f"gleanwork/{GH_CLOSED}", t=t)
    k_via_board = mk("greenhouse", f"gleanwork/{GH_CLOSED}x", source="hiringcafe>greenhouse", t=t)
    k_applied = mk("greenhouse", "gleanwork/777", t=t)
    t.set_status(k_applied, Status.TAILORED); t.set_status(k_applied, Status.PENDING_APPROVAL)
    t.set_status(k_applied, Status.APPROVED); t.set_status(k_applied, Status.SUBMITTED)
    s = Settings(companies=[Company(name="Glean", ats="greenhouse", slug="gleanwork")])
    monkeypatch.setattr(sources.httpx, "Client", lambda **kw: client)
    logs = []
    sources.discover(s, t, log=logs.append)
    assert t.get_job(k_gone)[1] == Status.CLOSED and t.get_job(k_via_board)[1] == Status.CLOSED
    assert t.get_job(k_live)[1] == Status.SHORTLISTED
    assert t.get_job(k_applied)[1] == Status.SUBMITTED                   # applied jobs are history, not touched
    assert any("2 closed since last time" in l for l in logs), logs
    # the posting comes back
    t.upsert_job(Job(source="greenhouse", external_id=f"gleanwork/{GH_CLOSED}", company="Glean", title="T",
                     url="u", ats="greenhouse"))
    assert t.get_job(k_gone)[1] == Status.DISCOVERED


def test_empty_board_response_never_closes_everything(tmp_path):
    t = Tracker(tmp_path / "t.db")
    k = mk("greenhouse", "gleanwork/1", t=t)
    logs = []
    assert liveness.sweep_board(t, "greenhouse", "gleanwork", set(), logs.append) == 0
    assert t.get_job(k)[1] == Status.SHORTLISTED and "not closing" in logs[0]


def test_tailoring_a_closed_posting_is_refused_before_any_claude_call(client, tmp_path, monkeypatch):
    from jobpilot import tailor
    t = Tracker(tmp_path / "t.db")
    k = mk("greenhouse", f"gleanwork/{GH_CLOSED}", t=t)
    monkeypatch.setattr(liveness, "Checker", lambda: _checker(client))
    monkeypatch.setattr(tailor, "tailor", lambda *a, **k: pytest.fail("called Claude for a closed job"))
    with pytest.raises(tailor.PostingClosed, match="marked closed"):
        tailor.build_packet(k, Settings(data_dir=tmp_path), t, profile=None)
    assert t.get_job(k)[1] == Status.CLOSED


def _checker(client):
    return RealChecker(client)


def test_pipeline_skips_closed_and_still_fills_its_quota(client, tmp_path, monkeypatch):
    from jobpilot import pipeline, tailor
    from jobpilot.models import Profile, TailoredPacket
    t = Tracker(tmp_path / "t.db")
    keys = [mk("greenhouse", f"gleanwork/{GH_CLOSED}", t=t), mk("greenhouse", f"gleanwork/{GH_OPEN}", t=t)]
    monkeypatch.setattr(liveness, "Checker", lambda: _checker(client))
    monkeypatch.setattr(pipeline, "load_profile", lambda p: Profile(name="T"))
    monkeypatch.setattr(pipeline, "run_matching", lambda *a, **k: {"scored": 0})
    monkeypatch.setattr(tailor, "tailor", lambda *a, **k: TailoredPacket(resume_markdown="# R", cover_letter="C"))
    import jobpilot.submit.forms as forms
    def no_form(*a, **k):
        raise RuntimeError("form unreadable")
    monkeypatch.setattr(forms, "prepare", no_form)
    r = pipeline.run(Settings(data_dir=tmp_path), t, max_tailor=1, skip_discover=True, log=lambda *_: None)
    assert len(r["closed"]) == 1 and len(r["queued"]) == 1
    assert t.get_job(keys[0])[1] == Status.CLOSED and t.get_job(keys[1])[1] == Status.PENDING_APPROVAL


def test_submit_refuses_closed_posting(client, tmp_path, monkeypatch):
    from jobpilot import approval
    from jobpilot.models import TailoredPacket
    import jobpilot.submit.forms as forms
    t = Tracker(tmp_path / "t.db")
    k = mk("greenhouse", f"gleanwork/{GH_CLOSED}", Status.TAILORED, t=t)
    resume = tmp_path / "r.docx"; resume.write_bytes(b"r")
    p = TailoredPacket(resume_markdown="# R", cover_letter="C", field_plan=[{"label": "n", "selector": "#n",
                       "kind": "text", "required": True, "options": [], "value": "x"}])
    h = p.content_hash(resume.read_bytes())
    t.save_packet(k, p, str(resume), h)
    approval.request(t, k); approval.approve(t, k, h)
    monkeypatch.setattr(liveness, "Checker", lambda: _checker(client))
    with pytest.raises(approval.ApprovalError, match="posting has closed"):
        forms.submit(k, Settings(data_dir=tmp_path), t, confirm=lambda *_: pytest.fail("asked to submit"))
    assert t.get_job(k)[1] == Status.CLOSED


def test_closed_transitions():
    for st in liveness.ACTIVE:
        assert Status.CLOSED in TRANSITIONS[st]
    assert Status.CLOSED not in TRANSITIONS[Status.SUBMITTED]

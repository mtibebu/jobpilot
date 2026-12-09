"""A company that switched ATS shows up as a 404 on its old board; JobPilot finds the new one."""
import httpx

from jobpilot.config import Settings
from jobpilot.db import Tracker
from jobpilot import sources
from jobpilot.sources.ats import find_board, slug_candidates

GH_JOBS = {"jobs": [{"id": 4584761005, "title": "Forward Deployed Engineer", "absolute_url":
                     "https://job-boards.greenhouse.io/hebbia/jobs/4584761005", "location": {"name": "New York"},
                     "content": "Build with customers.", "updated_at": "2026-11-30T00:00:00Z"}]}


def handler(req: httpx.Request):
    u = str(req.url)
    if "boards-api.greenhouse.io/v1/boards/hebbia/jobs" in u:
        return httpx.Response(200, json=GH_JOBS)
    if "api.lever.co" in u:
        return httpx.Response(200, json=[])
    return httpx.Response(404, json={})


_Client = httpx.Client


def client():
    return _Client(transport=httpx.MockTransport(handler))


def test_slug_candidates():
    assert slug_candidates("Hebbia", "hebbia")[0] == "hebbia"
    assert "mistral.ai" in slug_candidates("Mistral AI", "mistral")      # Ashby board named after the domain
    assert slug_candidates("Hebbia AI")[:2] == ["hebbia", "hebbiaai"]
    assert "scale-ai" in slug_candidates("Scale AI")


def test_find_board_skips_the_broken_one_and_ignores_empty_lever():
    assert find_board("Hebbia", "hebbia", client(), skip=("ashby", "hebbia")) == [("greenhouse", "hebbia", 1)]
    assert find_board("Nobody Corp", "", client()) == []


def test_discover_explains_a_moved_board(tmp_path, monkeypatch):
    s = Settings(companies=[{"name": "Hebbia", "ats": "ashby", "slug": "hebbia"}])
    monkeypatch.setattr(sources.httpx, "Client", lambda **kw: client())
    logs = []
    sources.discover(s, Tracker(tmp_path / "t.db"), log=logs.append)
    assert any("it's on greenhouse/hebbia (1 open)" in l and "ats: greenhouse, slug: hebbia" in l for l in logs), logs


def test_find_board_tries_domain_style_names():
    def h(req):
        if req.url.host == "api.ashbyhq.com" and req.url.path.endswith("/mistral.ai"):
            return httpx.Response(200, json={"jobs": [{"id": "1", "title": "Applied AI Engineer",
                                                       "jobUrl": "https://jobs.ashbyhq.com/mistral.ai/1",
                                                       "location": "Paris", "descriptionPlain": "x"}]})
        if req.url.host == "api.lever.co":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={})
    c = _Client(transport=httpx.MockTransport(h))
    assert find_board("Mistral AI", "mistral", c, skip=("lever", "mistral")) == [("ashby", "mistral.ai", 1)]


def test_resolve_keeps_ashby_board_names_with_spaces():
    from jobpilot.sources.ats import resolve_ats_url
    assert resolve_ats_url("https://jobs.ashbyhq.com/hippocratic%20ai/873d8ad7-9f41-48af-82a9-93ea6ed9139d") == \
        ("ashby", "hippocratic ai", "873d8ad7-9f41-48af-82a9-93ea6ed9139d")
    assert "hippocratic ai" in slug_candidates("Hippocratic AI", "hippocratic-ai")

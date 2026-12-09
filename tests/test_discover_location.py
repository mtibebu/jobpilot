"""Discovery doesn't store postings that are clearly outside your locations; unclear ones go to Claude."""
import httpx

from jobpilot import sources
from jobpilot.config import Settings
from jobpilot.db import Tracker

JOBS = {"jobs": [
    {"id": "1", "title": "Forward Deployed Engineer", "jobUrl": "https://jobs.ashbyhq.com/acme/1", "location": "London, UK",
     "isRemote": False, "descriptionPlain": "On-site in London."},
    {"id": "2", "title": "Forward Deployed Engineer", "jobUrl": "https://jobs.ashbyhq.com/acme/2", "location": "Remote - US",
     "isRemote": True, "descriptionPlain": "Remote."},
    {"id": "3", "title": "Applied AI Architect", "jobUrl": "https://jobs.ashbyhq.com/acme/3", "location": "Washington, DC",
     "isRemote": False, "descriptionPlain": "Hybrid."},
    {"id": "4", "title": "Solutions Architect", "jobUrl": "https://jobs.ashbyhq.com/acme/4", "location": "",
     "isRemote": False, "descriptionPlain": "Location flexible."},
    {"id": "5", "title": "Solutions Architect", "jobUrl": "https://jobs.ashbyhq.com/acme/5", "location": "San Francisco, CA",
     "isRemote": False, "descriptionPlain": "In office 3 days a week."}]}


def run(tmp_path, monkeypatch, **discovery):
    s = Settings(data_dir=tmp_path, companies=[{"name": "Acme", "ats": "ashby", "slug": "acme"}],
                 discovery={"follow_found_boards": False, **discovery})
    real = httpx.Client
    monkeypatch.setattr(sources.httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=JOBS))))
    t = Tracker(tmp_path / "t.db")
    logs = []
    sources.discover(s, t, log=logs.append)
    return t, logs


def test_out_of_area_postings_are_not_stored(tmp_path, monkeypatch):
    t, logs = run(tmp_path, monkeypatch)
    keys = {r["key"] for r in t.list_jobs(None, 100)}
    assert keys == {"ashby:acme/2", "ashby:acme/3", "ashby:acme/4"}        # US remote, DC, unclear (for Claude)
    assert any("Acme: 5 open, 3 new, 2 outside your locations or excluded" in l for l in logs), logs
    assert any("2 postings not stored" in l for l in logs)


def test_switch_off_and_already_tracked_jobs_stay(tmp_path, monkeypatch):
    t, _ = run(tmp_path, monkeypatch, skip_out_of_area=False)
    assert len(t.list_jobs(None, 100)) == 5
    t2, _ = run(tmp_path, monkeypatch)                                      # same db: London/SF already tracked
    assert len(t2.list_jobs(None, 100)) == 5

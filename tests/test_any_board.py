"""Any job board name works: VC portfolio boards (Getro, Consider), Y Combinator and others."""
import pytest

from jobpilot.sources import browser_boards as bb


@pytest.fixture(autouse=True)
def clean_boards():
    before = dict(bb.BOARDS)
    yield
    bb.BOARDS.clear(); bb.BOARDS.update(before)


def test_getro_board_links():
    bb.ensure_board("techstars", ["https://jobs.techstars.com/jobs?q=AI+"])
    raw = [{"href": "https://jobs.techstars.com/companies/lazarus/jobs/101684006-applied-ai-engineer#content"},
           {"href": "https://jobs.techstars.com/companies/lazarus/jobs/101684006-applied-ai-engineer?utm_source=x#content"},
           {"href": "https://jobs.techstars.com/companies/techstars"},                                   # company page
           {"href": "https://jobs.techstars.com/jobs?q=AI"},                                             # the search itself
           {"href": "https://job-boards.greenhouse.io/techstars57/jobs/8139474002"}]                     # straight to ATS
    got = bb.classify_links("techstars", raw)
    assert got["board"] == ["https://jobs.techstars.com/companies/lazarus/jobs/101684006-applied-ai-engineer"]
    assert got["ats"] == ["https://job-boards.greenhouse.io/techstars57/jobs/8139474002"]


def test_yc_and_consider_boards():
    bb.ensure_board("ycombinator", ["https://www.ycombinator.com/jobs"])
    got = bb.classify_links("ycombinator", [
        {"href": "https://www.ycombinator.com/companies/firecrawl/jobs/DqpIB81-forward-deployed-engineer"},
        {"href": "https://www.ycombinator.com/companies/firecrawl"}])
    assert got["board"] == ["https://www.ycombinator.com/companies/firecrawl/jobs/DqpIB81-forward-deployed-engineer"]
    spec = bb.ensure_board("sequoia", ["https://jobs.sequoiacap.com/jobs?skills=Machine+Learning"])
    assert spec.hosts == ("jobs.sequoiacap.com",) and not spec.manual_only


def test_known_boards_keep_their_tuned_readers():
    assert bb.ensure_board("linkedin", ["https://www.linkedin.com/jobs/search/?keywords=x"]) is bb.BOARDS["linkedin"]
    with pytest.raises(ValueError):
        bb.ensure_board("nothing", [])


def test_discover_reads_unknown_boards(tmp_path, monkeypatch):
    from jobpilot import sources
    from jobpilot.config import Settings
    from jobpilot.db import Tracker
    called = []
    monkeypatch.setattr(bb, "collect", lambda board, urls, *a, **k: called.append((board, urls)) or [])
    s = Settings(data_dir=tmp_path, browser_boards={"accel": ["https://jobs.accel.com/jobs?q=AI"]},
                 discovery={"role_searches": False, "follow_found_boards": False})
    logs = []
    sources.discover(s, Tracker(tmp_path / "t.db"), include_browser=True, log=logs.append)
    assert called == [("accel", ["https://jobs.accel.com/jobs?q=AI"])]
    assert any("accel: read with general rules for jobs.accel.com" in l for l in logs)

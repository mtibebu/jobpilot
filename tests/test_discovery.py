"""Discovery beyond the companies list: role-fit titles, role/location searches, followed boards."""
import httpx
import pytest

from jobpilot import sources
from jobpilot.config import Settings
from jobpilot.db import Tracker
from jobpilot.discovery import (board_urls, follow_found_boards, load_followed, role_search_urls, save_followed,
                                title_fits)
from jobpilot.models import Job

ROLES = ['Applied AI Architect', 'AI Solutions Architect', 'Principal Solutions Architect', 'ML/AI Engineering Lead',
         'Forward Deployed Engineer', 'Data Science Faculty']


@pytest.mark.parametrize("title", [
    "Principal Forward Deployed Engineer", "Forward Deployed Engineer, Federal", "AI Architect",
    "Senior Solutions Architect, Generative AI", "Solutions Architect", "Machine Learning Engineering Lead",
    "Head of AI Engineering", "Adjunct Faculty, Data Science", "Forward-Deployed Engineers (AI)",
    "Lead ML Engineer"])
def test_titles_that_fit(title):
    assert title_fits(title, ROLES), title


@pytest.mark.parametrize("title", [
    "MTS 1, Software Engineer", "Electrical Engineer, Manufacturing Test", "Data Center Infrastructure Engineer "
    "Intern, Summer 2027", "Staff Engineer, Cloud & Hyperscale Storage - Customer Technical Support",
    "Staff Backend Engineer, Admin Experience", "Accountant", "Deployment Engineer", "Enterprise Account Executive",
    "AI Research Intern"])
def test_titles_that_dont(title):
    assert not title_fits(title, ROLES), title


def test_extra_keywords_always_fit():
    assert title_fits("Customer Engineer, Gemini", ROLES, ["customer engineer"])


def _settings(targets=None, **kw):
    t = {"roles": ["Forward Deployed Engineer", "ML/AI Engineering Lead"],
         "location": {"onsite_areas": ["Washington, DC", "Arlington, VA"]}}
    return Settings(targets={**t, **(targets or {})}, **kw)


def test_role_search_urls_per_location():
    s = _settings()
    li = role_search_urls("linkedin", s)
    assert li[0] == ("https://www.linkedin.com/jobs/search/?keywords=Forward%20Deployed%20Engineer&f_TPR=r1209600"
                     "&location=Washington%2C%20DC&distance=25")
    assert li[1].endswith("&location=United%20States&f_WT=2")
    assert "keywords=ML%20AI%20Engineering%20Lead" in li[2] and len(li) == 4
    assert role_search_urls("builtin", s)[:2] == [
        "https://builtin.com/jobs/washington-dc?search=Forward+Deployed+Engineer",
        "https://builtin.com/jobs/remote?search=Forward+Deployed+Engineer"]
    assert role_search_urls("indeed", s)[1] == "https://www.indeed.com/jobs?q=Forward+Deployed+Engineer&fromage=14&l=Remote"
    assert role_search_urls("lennysjobs", s)[0] == ("https://www.trueup.io/jobs#q=Forward%20Deployed%20Engineer"
                                                    "&loc=Washington%2C%20DC%7CRemote")   # typed + Location filter


def test_board_urls_keep_yours_first_and_respect_switches():
    s = _settings(browser_boards={"builtin": ["https://builtin.com/jobs/office/ai"], "lennysjobs": ["https://www.trueup.io/jobs"],
                                  "indeed": []})
    urls = board_urls(s)
    assert urls["builtin"][0] == "https://builtin.com/jobs/office/ai" and len(urls["builtin"]) == 5
    assert urls["lennysjobs"] == ["https://www.trueup.io/jobs",
                                  "https://www.trueup.io/jobs#q=Forward%20Deployed%20Engineer&loc=Washington%2C%20DC%7CRemote",
                                  "https://www.trueup.io/jobs#q=ML%20AI%20Engineering%20Lead&loc=Washington%2C%20DC%7CRemote"]
    assert len(urls["linkedin"]) == 4                       # in role_search_boards by default
    assert "indeed" not in urls                             # an empty placeholder doesn't switch it on
    s.discovery.role_search_boards = ["builtin", "linkedin", "indeed"]
    assert len(board_urls(s)["indeed"]) == 4
    s.discovery.role_searches = False
    assert "linkedin" not in board_urls(s)


def _job(ats, slug, jid, title, company, source=None):
    return Job(source=source or f"builtin>{ats}", external_id=f"{slug}/{jid}", company=company, title=title,
               url=f"https://x/{jid}", ats=ats, description="d")


def test_follow_found_boards(tmp_path):
    s = _settings(data_dir=tmp_path, companies=[{"name": "OpenAI", "ats": "ashby", "slug": "openai"}],
                  targets={"roles": ["Forward Deployed Engineer"], "exclude_companies": ["Palantir"]})
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(_job("ashby", "betterup", "b389", "Principal Forward Deployed Engineer", "BetterUp"))
    t.upsert_job(_job("greenhouse", "acme", "1", "Electrical Engineer", "Acme"))          # not a target role
    t.upsert_job(_job("ashby", "openai", "2", "Forward Deployed Engineer", "OpenAI"))      # already a company
    t.upsert_job(_job("lever", "palantir", "3", "Forward Deployed Engineer", "Palantir"))  # excluded
    added = follow_found_boards(s, t, log=lambda *a: None)
    assert [(b["ats"], b["slug"]) for b in added] == [("ashby", "betterup")]
    assert "Principal Forward Deployed Engineer (builtin)" in added[0]["found_via"]
    assert follow_found_boards(s, t, log=lambda *a: None) == []                           # once only
    assert load_followed(s)[0]["name"] == "BetterUp"


def test_discover_reads_followed_boards_and_unfollows_gone_ones(tmp_path, monkeypatch):
    s = _settings(data_dir=tmp_path)
    save_followed(s, [{"name": "BetterUp", "ats": "ashby", "slug": "betterup"},
                      {"name": "Gone", "ats": "ashby", "slug": "gone"},
                      {"name": "Muted", "ats": "ashby", "slug": "muted", "muted": True}])
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/betterup"):
            return httpx.Response(200, json={"jobs": [{"id": "b389", "title": "Principal Forward Deployed Engineer",
                                                       "jobUrl": "https://jobs.ashbyhq.com/betterup/b389",
                                                       "location": "Remote", "isRemote": True,
                                                       "descriptionPlain": "FDE", "publishedAt": "2026-12-01"}]})
        return httpx.Response(404, json={})
    real = httpx.Client
    monkeypatch.setattr(sources.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    t = Tracker(tmp_path / "t.db")
    logs = []
    sources.discover(s, t, log=logs.append)
    assert t.get_job("ashby:betterup/b389")[0].title == "Principal Forward Deployed Engineer"
    assert not any("muted" in c for c in calls)
    assert [b["slug"] for b in load_followed(s)] == ["betterup", "muted"]
    assert any("Gone: its ashby board is gone (404)" in l and "unfollowed" in l for l in logs)


def test_cli_followed_lists_and_mutes(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from jobpilot import cli
    s = _settings(data_dir=tmp_path)
    save_followed(s, [{"name": "BetterUp", "ats": "ashby", "slug": "betterup", "found_via": "FDE (builtin)"}])
    monkeypatch.setattr(cli, "_ctx", lambda: (s, None))
    out = CliRunner().invoke(cli.app, ["followed", "--mute", "betterup"])
    assert out.exit_code == 0, out.output
    assert "(muted) BetterUp" in out.output and load_followed(s)[0]["muted"] is True


def test_follow_uses_the_board_name_in_the_jobs_own_link(tmp_path):
    s = _settings(data_dir=tmp_path, targets={"roles": ["Forward Deployed Engineer"]})
    t = Tracker(tmp_path / "t.db")
    j = _job("ashby", "hippocratic-ai", "873d8ad7-9f41-48af-82a9-93ea6ed9139d",
             "Forward Deployed Engineer (Mid/Senior) - Remote w/Travel", "Hippocratic AI", source="ashby")
    j.url = "https://jobs.ashbyhq.com/hippocratic%20ai/873d8ad7-9f41-48af-82a9-93ea6ed9139d"
    t.upsert_job(j)
    added = follow_found_boards(s, t, log=lambda *a: None)
    assert added[0]["slug"] == "hippocratic ai"


def test_renamed_followed_board_is_moved_not_dropped(tmp_path, monkeypatch):
    s = _settings(data_dir=tmp_path)
    save_followed(s, [{"name": "Hippocratic AI", "ats": "ashby", "slug": "hippocratic-ai"}])

    def handler(req):
        if req.url.host == "api.ashbyhq.com" and req.url.path.endswith("/hippocratic ai"):
            return httpx.Response(200, json={"jobs": [{"id": "873d8ad7", "title": "Forward Deployed Engineer",
                                                       "jobUrl": "https://jobs.ashbyhq.com/hippocratic%20ai/873d8ad7",
                                                       "location": "Remote", "descriptionPlain": "FDE"}]})
        if req.url.host == "api.lever.co":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={})
    real = httpx.Client
    monkeypatch.setattr(sources.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler)))
    logs = []
    sources.discover(s, Tracker(tmp_path / "t.db"), log=logs.append)
    assert any("board moved from ashby/hippocratic-ai to ashby/hippocratic ai" in l for l in logs), logs
    assert load_followed(s)[0]["slug"] == "hippocratic ai"


def test_wellfound_searches_use_its_role_names_and_dc_page():
    s = _settings()
    assert role_search_urls("wellfound", s)[:2] == [
        "https://wellfound.com/role/r/solutions-architect",
        "https://wellfound.com/role/l/solutions-architect/district-of-columbia"]
    s.targets.location.allow_us_remote = False
    assert all("/role/l/" in u for u in role_search_urls("wellfound", s))


def test_listings_outside_your_area_are_skipped_before_opening(tmp_path):
    from jobpilot.sources import browser_boards as bb
    s = _settings()
    assert bb.in_your_area({"location": "Remote - US"}, s)
    assert bb.in_your_area({"location": "Arlington, VA"}, s)
    assert bb.in_your_area({"location": ""}, s)                       # unclear: kept for Claude
    assert not bb.in_your_area({"location": "London, UK"}, s)
    assert not bb.in_your_area({"location": "San Francisco, CA"}, s)
    s.discovery.skip_out_of_area = False
    assert bb.in_your_area({"location": "London, UK"}, s)

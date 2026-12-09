"""Job-site listings with only a title (TrueUp without sign-in) are matched to the employer's public board."""
import httpx

from jobpilot.sources import ats
from jobpilot.sources.ats import CompanyBoards, same_title

ASHBY = {"jobs": [
    {"id": "b3896344", "title": "Principal Forward Deployed Engineer", "jobUrl": "https://jobs.ashbyhq.com/betterup/b3896344",
     "location": "Remote", "isRemote": True, "descriptionPlain": "Build AI coaching with enterprise customers.",
     "publishedAt": "2026-11-30"},
    {"id": "x1", "title": "Forward Deployed Engineer", "jobUrl": "https://jobs.ashbyhq.com/betterup/x1",
     "location": "SF", "isRemote": False, "descriptionPlain": "FDE", "publishedAt": "2026-11-30"}]}


def client(calls):
    def handler(req):
        calls.append(str(req.url))
        if req.url.host == "api.ashbyhq.com" and req.url.path.endswith("/betterup"):
            return httpx.Response(200, json=ASHBY)
        if req.url.host == "api.lever.co":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_same_title():
    assert same_title("Principal Forward Deployed Engineer", "Principal Forward-Deployed Engineer (Remote)") == 1.0
    assert same_title("Principal Forward Deployed Engineer", "Forward Deployed Engineer") < 0.8
    assert same_title("Solutions Architect", "Accountant") == 0.0


def test_match_picks_the_exact_posting_and_caches_the_board():
    calls = []
    b = CompanyBoards(client(calls))
    job = b.match("BetterUp", "Principal Forward Deployed Engineer", "betterup.com")
    assert job.external_id == "betterup/b3896344" and job.ats == "ashby" and "coaching" in job.description
    n = len(calls)
    assert b.match("BetterUp", "Forward Deployed Engineer", "betterup.com").external_id == "betterup/x1"
    assert len(calls) == n                                         # board read once per run
    assert b.match("BetterUp", "Chief Coaching Officer", "betterup.com") is None
    assert b.match("Nowhere Inc", "Forward Deployed Engineer") is None


def test_import_page_uses_company_boards(tmp_path, monkeypatch):
    from jobpilot.config import Settings
    from jobpilot.sources import browser_boards as bb
    calls = []
    real = CompanyBoards.__init__
    monkeypatch.setattr(CompanyBoards, "__init__", lambda self, c=None: real(self, client(calls)))
    monkeypatch.setattr(bb, "CompanyBoards", CompanyBoards)
    page = tmp_path / "trueup.html"
    page.write_text('<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"initialJobs":{"hits":['
                    '{"objectID":"t1","job_id":"t1","title":"Principal Forward Deployed Engineer","company_name":"BetterUp",'
                    '"normalized_domain":"betterup.com","location":"Remote"},'
                    '{"objectID":"t2","job_id":"t2","title":"Accountant","company_name":"BetterUp","location":"Remote"}]}}}}'
                    '</script>')
    s = Settings(targets={"roles": ["Forward Deployed Engineer"]})
    jobs = bb.import_page(page, "lennysjobs", s, log=lambda *a: None)
    assert [(j.source, j.external_id) for j in jobs] == [("lennysjobs>ashby", "betterup/b3896344")]

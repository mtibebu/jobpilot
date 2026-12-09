"""Built In and Wellfound are job boards (not ATSs): read through the browser, handed to the ATS when linked."""
from jobpilot.sources.browser_boards import BOARDS, canonical, classify_links


def test_builtin_links():
    raw = [{"href": "https://builtin.com/job/manager-software-engineering-platform-engineering/12504018?utm=x"},
           {"href": "https://builtin.com/jobs/washington-dc?page=2"},                 # search page, not a job
           {"href": "https://builtin.com/company/circle"},
           {"href": "https://job-boards.greenhouse.io/circle/jobs/7654321"}]          # straight to the ATS
    got = classify_links("builtin", raw)
    assert got["board"] == ["https://builtin.com/job/manager-software-engineering-platform-engineering/12504018"]
    assert got["ats"] == ["https://job-boards.greenhouse.io/circle/jobs/7654321"]
    assert got["heuristic"] == []


def test_wellfound_links_canonical_by_id():
    raw = [{"href": "https://wellfound.com/jobs/5137402-forward-deployed-engineer-clone"},
           {"href": "https://wellfound.com/jobs/5137402-solutions-architect?ref=x"},   # same job, other slug
           {"href": "https://wellfound.com/role/r/solutions-architect?page=2"},
           {"href": "https://wellfound.com/company/flow-engineering/jobs"}]
    got = classify_links("wellfound", raw)
    # one entry per job number, and the link keeps its slug: wellfound.com/jobs/<number> alone is a 404
    assert got["board"] == ["https://wellfound.com/jobs/5137402-forward-deployed-engineer-clone"]
    assert canonical("wellfound", "https://angel.co/jobs/4889911-fde?x=1") == "https://wellfound.com/jobs/4889911-fde"
    assert BOARDS["wellfound"].login_wall.search("https://wellfound.com/login?redirect=x")
    assert not BOARDS["builtin"].manual_only and not BOARDS["wellfound"].manual_only

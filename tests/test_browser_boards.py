"""Real-browser tests for the board readers. The board domains are routed to local fixture pages, so these
run offline and reproduce the failure modes: challenge words in normal page source, results loading
only when an inner panel scrolls, LinkedIn slug URLs, Indeed cards keyed by data-jk."""
import os
import shutil

import pytest

from jobpilot.config import Browser, Settings
from jobpilot.models import Job
from jobpilot.sources import browser_boards as bb

CHROME = shutil.which("google-chrome") or shutil.which("chromium")
needs_browser = pytest.mark.skipif(not CHROME, reason="no Chrome/Chromium available")

HIRINGCAFE_SEARCH = """<!doctype html><html><head><title>HiringCafe - AI architect</title>
<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>
<script>window.__cfg={captcha:'recaptcha', challenge:'cf-challenge'}</script></head>
<body><div id="feed" style="height:300px;overflow-y:auto">
  <div id="list"></div><div style="height:400px"></div></div>
<script>
let page = 0;
function more(){ if(page>=3) return; page++;
  const l=document.getElementById('list');
  for(let i=0;i<4;i++){ const n=page*10+i; const d=document.createElement('div'); d.style.height='120px';
    d.innerHTML = (n%4===0)
      ? `<a href="https://job-boards.greenhouse.io/acme/jobs/${9000+n}">Apply at Acme</a>`
      : `<a href="https://hiringcafe.com/viewjob/job${n}abc">Applied AI Architect ${n}</a>`;
    l.appendChild(d);} }
setTimeout(more, 300);           // first batch arrives after load, like a SPA fetch
document.getElementById('feed').addEventListener('scroll', e => {
  const f=e.target; if (f.scrollTop + f.clientHeight >= f.scrollHeight - 20) setTimeout(more, 200); });
</script>
<a href="https://hiringcafe.com/jobs/healthcare-ai">Healthcare AI jobs</a>
<a href="https://hiringcafe.com/companies">Companies</a>
</body></html>"""

POSTING = """<!doctype html><html><head><title>{t} | HiringCafe</title></head><body>
<h1>{t}</h1><div class="company-name">Acme AI</div><p>{body}</p></body></html>"""

LINKEDIN_SEARCH = """<!doctype html><html><head><title>Jobs | LinkedIn</title></head><body><ul>
<li data-occludable-job-id="4111111111"><a href="/jobs/view/senior-applied-ai-architect-at-acme-4111111111/?trk=x">A</a></li>
<li data-occludable-job-id="4222222222"><div>card without link</div></li>
<li><a href="https://www.linkedin.com/jobs/search/?currentJobId=4333333333&keywords=fde">B</a></li>
<li><a href="https://www.linkedin.com/company/acme/">Acme</a></li>
</ul></body></html>"""

INDEED_SEARCH = """<!doctype html><html><head><title>AI Architect Jobs | Indeed</title></head><body>
<a class="jcs-JobTitle" href="/rc/clk?jk=aaa111&bb=xyz&from=serp">Applied AI Architect</a>
<a class="jcs-JobTitle" data-jk="bbb222" role="button">Forward Deployed Engineer</a>
<a href="/q-ai-architect-jobs.html">More searches</a>
</body></html>"""

CHALLENGE = """<!doctype html><html><head><title>Just a moment...</title></head>
<body><h1>Verify you are human by completing the action below.</h1></body></html>"""


def settings(tmp_path):
    from jobpilot.location import EXAMPLE_DC_AREAS                  # the worked example: DC area + US remote
    return Settings(data_dir=tmp_path / "data", targets={"location": {"onsite_areas": EXAMPLE_DC_AREAS}},
                    browser=Browser(executable_path=CHROME, args=["--no-sandbox"], max_scroll_rounds=6,
                                    challenge_wait_s=3))


def route(ctx_or_page, pages: dict[str, str]):
    def handler(r):
        url = r.request.url
        for prefix, html in pages.items():
            if url.startswith(prefix):
                return r.fulfill(status=200, content_type="text/html", body=html)
        return r.fulfill(status=200, content_type="text/html",
                         body=POSTING.format(t="Forward Deployed Engineer", body="Build agents. " * 40))
    ctx_or_page.route("**/*", handler)


@pytest.fixture
def patched_launch(monkeypatch):
    """Route every page JobPilot's browser opens to fixtures."""
    pages: dict[str, str] = {}
    real = bb._launch

    def launch(pw, s, headless):
        ctx = real(pw, s, True)
        route(ctx, pages)
        return ctx
    monkeypatch.setattr(bb, "_launch", launch)
    monkeypatch.setattr(bb, "_pause", lambda *a, **k: None)
    return pages


# ---------- pure classification ------------------------------------------------
def test_classify_hiringcafe_both_domains_and_skips_category_pages():
    raw = [{"href": u, "text": ""} for u in [
        "https://hiringcafe.com/viewjob/abc123", "https://hiring.cafe/viewjob/def456",
        "https://hiringcafe.com/jobs/healthcare-ai", "https://hiringcafe.com/companies",
        "https://jobs.ashbyhq.com/openai/11111111-2222-3333-4444-555555555555"]]
    got = bb.classify_links("hiringcafe", raw)
    assert got["board"] == ["https://hiringcafe.com/viewjob/abc123", "https://hiring.cafe/viewjob/def456"]
    assert got["ats"] == ["https://jobs.ashbyhq.com/openai/11111111-2222-3333-4444-555555555555"]
    assert "https://hiringcafe.com/companies" not in got["heuristic"]


def test_extra_patterns_from_config():
    raw = [{"href": "https://www.lennysjobs.com/p/role-xyz", "text": ""}]
    assert bb.classify_links("lennysjobs", raw)["board"] == []
    got = bb.classify_links("lennysjobs", raw, {"lennysjobs": [r"lennysjobs\.com/p/"]})
    assert got["board"] == ["https://www.lennysjobs.com/p/role-xyz"]


def test_normal_page_source_with_captcha_words_is_not_a_challenge():
    class P:
        def __init__(s, title, text): s._t, s._x = title, text
        def title(s): return s._t
        def inner_text(s, *_ , **__): return s._x
    assert not bb.is_challenge(P("HiringCafe", "Applied AI Architect · Remote · $250K"))
    assert bb.is_challenge(P("Just a moment...", ""))
    assert bb.is_challenge(P("Security", "Verify you are human by completing the action below."))


# ---------- real browser --------------------------------------------------------
@needs_browser
def test_hiringcafe_lazy_inner_scroll_ats_links_and_no_detail_visits(tmp_path, patched_launch, monkeypatch):
    patched_launch["https://hiringcafe.com/?"] = HIRINGCAFE_SEARCH
    fetched = []

    def fake_fetch(ats, slug, jid, company=""):
        fetched.append((ats, slug, jid))
        return Job(source=ats, external_id=f"{slug}/{jid}", company="Acme", title="AAA", url="u", ats=ats)
    monkeypatch.setattr(bb, "fetch_single", fake_fetch)
    logs = []
    jobs = bb.collect("hiringcafe", ["https://hiringcafe.com/?searchState=x"], settings(tmp_path),
                      max_jobs=50, headless=True, log=logs.append)
    summary = next(l for l in logs if "links ->" in l)
    assert "3 ATS" in summary and "9 job pages" in summary, summary     # all 3 scroll batches loaded
    assert len(fetched) == 3 and fetched[0] == ("greenhouse", "acme", "9012")
    assert len(jobs) == 3 and {j.source for j in jobs} == {"hiringcafe>greenhouse"}
    assert any("skipping 9 hiringcafe job pages" in l for l in logs)   # no per-job visits -> no re-checks
    assert not any("Please complete it" in l for l in logs)            # no false challenge wait


@needs_browser
def test_linkedin_slug_urls_and_job_id_attributes(tmp_path, patched_launch):
    patched_launch["https://www.linkedin.com/jobs/search"] = LINKEDIN_SEARCH
    logs = []
    jobs = bb.collect("linkedin", ["https://www.linkedin.com/jobs/search/?keywords=ai"], settings(tmp_path),
                      max_jobs=10, headless=True, log=logs.append)
    urls = sorted(j.url for j in jobs)
    assert urls == ["https://www.linkedin.com/jobs/view/4111111111/", "https://www.linkedin.com/jobs/view/4222222222/",
                    "https://www.linkedin.com/jobs/view/4333333333/"], logs


@needs_browser
def test_indeed_href_and_data_jk(tmp_path, patched_launch):
    patched_launch["https://www.indeed.com/jobs"] = INDEED_SEARCH
    jobs = bb.collect("indeed", ["https://www.indeed.com/jobs?q=ai+architect"], settings(tmp_path),
                      max_jobs=10, headless=True, log=lambda *_: None)
    assert sorted(j.url for j in jobs) == ["https://www.indeed.com/viewjob?jk=aaa111",
                                           "https://www.indeed.com/viewjob?jk=bbb222"]


@needs_browser
def test_real_challenge_waits_then_skips_and_empty_page_saves_debug(tmp_path, patched_launch):
    patched_launch["https://hiringcafe.com/?"] = CHALLENGE
    s = settings(tmp_path)
    logs = []
    jobs = bb.collect("hiringcafe", ["https://hiringcafe.com/?searchState=x"], s, headless=True, log=logs.append)
    assert jobs == []
    assert any("verification check" in l for l in logs) and any("verification not completed" in l for l in logs)
    assert any("jobpilot import-page --latest --board hiringcafe" in l for l in logs)

    patched_launch["https://hiringcafe.com/?"] = "<html><head><title>Empty</title></head><body>No results</body></html>"
    logs.clear()
    bb.collect("hiringcafe", ["https://hiringcafe.com/?searchState=y"], s, headless=True, log=logs.append)
    saved = next(l for l in logs if "Saved page" in l)
    d = next((s.debug_dir).iterdir())
    assert (d / "page.html").exists() and (d / "links.tsv").exists() and (d / "summary.json").exists(), saved


def test_canonical_urls_dedupe_same_job():
    raw = [{"href": "https://www.linkedin.com/jobs/view/senior-ai-architect-at-acme-4111111111/?trk=a"},
           {"href": "https://www.linkedin.com/jobs/view/4111111111/?refId=b"},
           {"href": "", "li": "4111111111"}]
    assert bb.classify_links("linkedin", raw)["board"] == ["https://www.linkedin.com/jobs/view/4111111111/"]
    raw = [{"href": "https://www.indeed.com/rc/clk?jk=aaa111&from=serp"},
           {"href": "https://www.indeed.com/viewjob?jk=aaa111&tk=zz"}, {"href": "", "jk": "aaa111"}]
    assert bb.classify_links("indeed", raw)["board"] == ["https://www.indeed.com/viewjob?jk=aaa111"]


# ---------- TrueUp / Lenny's Jobs: real saved page --------------------------------
FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "trueup_jobs_page.html")


def test_real_trueup_page_listings_are_extracted():
    hits = bb.extract_hits(open(FIXTURE).read())
    assert len(hits) == 15
    assert hits[0]["title"] == "Accountant" and hits[0]["company_name"] == "EquipmentShare"
    assert hits[1]["title"] == "Sector Analyst, MI-Data" and hits[1]["salary_range_max"] == 115000
    job = bb.hit_to_job(hits[1], "lennysjobs", "https://www.trueup.io/jobs")
    assert job.key == "lennysjobs:67558f84-f43b-4d41-bc42-1ac70f1b050a"
    assert job.salary == "$95,000 - $115,000" and "Skills: SQL, Python" in job.description


def test_title_keywords_filter_listings():
    kw = bb.title_keywords(["Applied AI Architect", "Forward Deployed Engineer", "ML/AI Engineering Lead"])
    assert {"ai", "architect", "engineer", "forward", "deployed"} <= set(kw) and "lead" not in kw
    assert bb.title_matches("Staff Backend Engineer, Admin Experience", kw)   # the old, loose filter
    assert bb.title_matches("Applied AI Architect, Startups", kw)
    assert not bb.title_matches("Accountant", kw)
    assert not bb.title_matches("Sector Analyst, MI-Data", kw)


def test_import_page_from_saved_trueup_html(tmp_path, monkeypatch):
    s = settings(tmp_path)
    s.targets.roles = ["Applied AI Architect", "Forward Deployed Engineer"]
    monkeypatch.setattr(bb, "fetch_single", lambda *a, **k: None)
    # None of this page's 15 listings is one of those roles (it's TrueUp's unfiltered feed), so none are kept
    assert bb.import_page(FIXTURE, "lennysjobs", s, log=lambda *_: None) == []
    s.browser.title_keywords = ["backend engineer"]                # your own keywords still widen the filter
    jobs = bb.import_page(FIXTURE, "lennysjobs", s, log=lambda *_: None)
    assert [j.title for j in jobs] == ["Staff Backend Engineer, Admin Experience"]
    assert all(j.source == "lennysjobs" for j in jobs)


def test_import_page_with_escaped_ats_links(tmp_path, monkeypatch):
    page = tmp_path / "saved.html"
    page.write_text('<script id="__NEXT_DATA__">{"jobs":[{"apply_url":"https:\\/\\/jobs.ashbyhq.com\\/openai'
                    '\\/11111111-2222-3333-4444-555555555555"},{"apply_url":"https:\\u002F\\u002Fjob-boards.greenhouse.io'
                    '\\u002Fanthropic\\u002Fjobs\\u002F5079562008"}]}</script>')
    calls = []

    def fake(ats, slug, jid, company=""):
        calls.append((ats, slug, jid))
        return Job(source=ats, external_id=f"{slug}/{jid}", company=slug, title="t", url="u", ats=ats)
    monkeypatch.setattr(bb, "fetch_single", fake)
    jobs = bb.import_page(page, "hiringcafe", settings(tmp_path), log=lambda *_: None)
    assert calls == [("ashby", "openai", "11111111-2222-3333-4444-555555555555"),
                     ("greenhouse", "anthropic", "5079562008")]
    assert {j.source for j in jobs} == {"hiringcafe>ashby", "hiringcafe>greenhouse"}


# ---------- TrueUp-style pop-ups, live browser ---------------------------------------
TRUEUP_DIALOG_PAGE = """<!doctype html><html><head><title>TrueUp Tech Jobs</title></head><body>
<script>window.__data = {"results":[{"hits":[
 {"objectID":"j1","job_id":"j1","title":"Applied AI Architect","company_name":"Acme AI","location":"Remote"},
 {"objectID":"j2","job_id":"j2","title":"Forward Deployed Engineer","company_name":"Beta","location":"DC"},
 {"objectID":"j3","job_id":"j3","title":"Accountant","company_name":"Gamma","location":"MO"}]}]};</script>
<div><button data-slot="dialog-trigger" aria-haspopup="dialog" onclick="openD('j1')">Applied AI Architect</button></div>
<div><button data-slot="dialog-trigger" aria-haspopup="dialog" onclick="openD('j2')">Forward Deployed Engineer</button></div>
<div><button data-slot="dialog-trigger" aria-haspopup="dialog" onclick="openD('j3')">Accountant</button></div>
<script>
const D = {
 j1: '<h2>Applied AI Architect</h2><p>Design agentic systems.</p><a href="https://job-boards.' + 'greenhouse.io/acme/jobs/777">Apply</a>',   // built at click time, like the real site
 j2: '<h2>Forward Deployed Engineer</h2><p>' + 'Ship LLM apps with customers. '.repeat(20) + '</p><a href="https://careers.beta.example/apply/42">Apply</a>'};
function openD(id){ const d=document.createElement('div'); d.setAttribute('role','dialog'); d.innerHTML=D[id]||'';
  document.body.appendChild(d);
  document.addEventListener('keydown', function esc(e){ if(e.key==='Escape'){ d.remove(); document.removeEventListener('keydown', esc);} }); }
</script></body></html>"""


@needs_browser
def test_trueup_dialogs_give_ats_link_or_description(tmp_path, patched_launch, monkeypatch):
    patched_launch["https://www.trueup.io/jobs"] = TRUEUP_DIALOG_PAGE
    s = settings(tmp_path)
    s.targets.roles = ["Applied AI Architect", "Forward Deployed Engineer"]
    fetched = []

    def fake_fetch(ats, slug, jid, company=""):
        fetched.append((ats, slug, jid, company))
        return Job(source=ats, external_id=f"{slug}/{jid}", company=company, title="Applied AI Architect",
                   url=f"https://job-boards.greenhouse.io/{slug}/jobs/{jid}", ats=ats)
    monkeypatch.setattr(bb, "fetch_single", fake_fetch)
    logs = []
    jobs = bb.collect("lennysjobs", ["https://www.trueup.io/jobs"], s, headless=True, log=logs.append)
    assert any("3 listed jobs, 2 match your target titles" in l for l in logs), logs
    by_title = {j.title: j for j in jobs}
    assert fetched == [("greenhouse", "acme", "777", "Acme AI")]
    assert by_title["Applied AI Architect"].source == "lennysjobs>greenhouse"
    fde = by_title["Forward Deployed Engineer"]
    assert fde.source == "lennysjobs" and "Ship LLM apps" in fde.description
    assert fde.apply_url == "https://careers.beta.example/apply/42" and fde.company == "Beta"
    assert "Accountant" not in by_title


# ---------- background search requests (HiringCafe-style) -----------------------------
XHR_PAGE = """<!doctype html><html><head><title>HiringCafe</title></head><body><div id="r"></div>
<script>fetch('https://hiringcafe.com/api/search-jobs', {method:'POST'}).then(r=>r.json()).then(d=>{
  document.getElementById('r').innerText = d.results.length + ' jobs'; });</script></body></html>"""
XHR_JSON = ('{"results":[{"job_information":{"title":"AI Architect"},"apply_url":"https:\\/\\/jobs.lever.co\\/acme'
            '\\/0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"}]}')


@needs_browser
def test_ats_links_from_background_json_requests(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    real = bb._launch

    def launch(pw, s, headless):
        ctx = real(pw, s, True)

        def handler(r):
            if "/api/search-jobs" in r.request.url:
                return r.fulfill(status=200, content_type="application/json", body=XHR_JSON)
            return r.fulfill(status=200, content_type="text/html", body=XHR_PAGE)
        ctx.route("**/*", handler)
        return ctx
    monkeypatch.setattr(bb, "_launch", launch)
    got = []
    monkeypatch.setattr(bb, "fetch_single", lambda *a, **k: got.append(a) or
                        Job(source=a[0], external_id=f"{a[1]}/{a[2]}", company="Acme", title="t", url="u", ats=a[0]))
    jobs = bb.collect("hiringcafe", ["https://hiringcafe.com/?searchState=z"], settings(tmp_path),
                      headless=True, log=lambda *_: None)
    assert got == [("lever", "acme", "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b")] and len(jobs) == 1


# ---------- the verification loop -----------------------------------------------------
RECHECK_PAGE = """<!doctype html><html><head><title>Just a moment...</title></head>
<body><h1 id="h">Verify you are human by completing the action below.</h1>
<script>
setTimeout(()=>{ document.title='HiringCafe'; document.getElementById('h').innerText='Results'; }, 1000);
setTimeout(()=>{ document.title='Just a moment...'; document.getElementById('h').innerText='Verify you are human'; }, 5000);
</script></body></html>"""


@needs_browser
def test_repeated_verification_stops_instead_of_looping(tmp_path, patched_launch):
    patched_launch["https://hiringcafe.com/?"] = RECHECK_PAGE
    s = settings(tmp_path)
    s.browser.challenge_wait_s = 30
    logs = []
    import time
    t0 = time.time()
    jobs = bb.collect("hiringcafe", ["https://hiringcafe.com/?searchState=q", "https://hiringcafe.com/?searchState=q2"],
                      s, headless=True, log=logs.append)
    assert jobs == [] and time.time() - t0 < 25
    assert sum("Please complete it" in l for l in logs) == 1            # asked you once
    stop = next(l for l in logs if "asked for verification again" in l)
    assert "jobpilot import-page" in stop
    assert not any("q2" in l for l in logs)                             # didn't move on to more pages


# ---------- HiringCafe as a manual board ----------------------------------------------
def test_discover_skips_manual_only_boards(tmp_path, monkeypatch):
    from jobpilot import sources
    from jobpilot.db import Tracker
    called = []
    monkeypatch.setattr(bb, "collect", lambda *a, **k: called.append(a) or [])
    s = settings(tmp_path)
    s.browser_boards = {"hiringcafe": ["https://hiringcafe.com/?searchState=x"]}
    logs = []
    sources.discover(s, Tracker(tmp_path / "t.db"), include_browser=True, log=logs.append)
    assert called == []
    assert any("hiringcafe: skipped" in l and "import-page --latest --board hiringcafe" in l for l in logs)


HIRINGCAFE_SAVED = """<html><head><link rel="canonical" href="https://hiringcafe.com/"></head><body>
<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"jobs":[
 {"id":"a1","apply_url":"https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/DC/Applied-AI-Architect_R123",
  "job_information":{"title":"Applied AI Architect","description":"Design agentic AI systems on AWS."},
  "v5_processed_company_data":{"name":"Acme Bank"},"v5_processed_job_data":{"formatted_workplace_location":"Washington, DC"}},
 {"id":"a2","apply_url":"https://job-boards.greenhouse.io/anthropic/jobs/5079562008",
  "job_information":{"title":"Forward Deployed Engineer, Applied AI"},"v5_processed_company_data":{"name":"Anthropic"}},
 {"id":"a3","apply_url":"https://beta.wd1.myworkdayjobs.com/x/job/Accountant_R9",
  "job_information":{"title":"Accountant"},"v5_processed_company_data":{"name":"Beta"}}
]}}}</script></body></html>"""


def test_extract_job_records_from_embedded_data():
    recs = bb.extract_job_records(HIRINGCAFE_SAVED)
    assert [r["title"] for r in recs] == ["Applied AI Architect", "Forward Deployed Engineer, Applied AI", "Accountant"]
    assert recs[0]["company"] == "Acme Bank" and recs[0]["location"] == "Washington, DC"
    assert "agentic" in recs[0]["description"]


def test_import_saved_hiringcafe_page(tmp_path, monkeypatch):
    page = tmp_path / "HiringCafe.html"
    page.write_text(HIRINGCAFE_SAVED)
    s = settings(tmp_path)
    s.targets.roles = ["Applied AI Architect", "Forward Deployed Engineer"]
    fetched = []

    def fake(ats, slug, jid, company=""):
        fetched.append((ats, slug, jid))
        return Job(source=ats, external_id=f"{slug}/{jid}", company="Anthropic",
                   title="Forward Deployed Engineer, Applied AI (Federal Civilian)", url="u", ats=ats)
    monkeypatch.setattr(bb, "fetch_single", fake)
    logs = []
    jobs = bb.import_page(page, "hiringcafe", s, log=logs.append)
    assert fetched == [("greenhouse", "anthropic", "5079562008")]           # ATS posting via API, once
    by_title = {j.title: j for j in jobs}
    wd = by_title["Applied AI Architect"]                                    # Workday: manual-apply entry
    assert wd.source == "hiringcafe" and wd.ats is None and wd.company == "Acme Bank"
    assert wd.apply_url.startswith("https://acme.wd5.myworkdayjobs.com/")
    assert "Accountant" not in by_title and len(jobs) == 2
    assert "1 employer postings fetched" in logs[0]


def test_latest_saved_page_picks_newest_html(tmp_path):
    import time as _t
    old = tmp_path / "old.html"; old.write_text("x")
    new = tmp_path / "new.htm"; new.write_text("y")
    (tmp_path / "notes.txt").write_text("z")
    os.utime(old, (_t.time() - 600, _t.time() - 600))
    assert bb.latest_saved_page(tmp_path) == new
    os.utime(new, (_t.time() - 3 * 86400, _t.time() - 3 * 86400))
    os.utime(old, (_t.time() - 3 * 86400, _t.time() - 3 * 86400))
    assert bb.latest_saved_page(tmp_path) is None

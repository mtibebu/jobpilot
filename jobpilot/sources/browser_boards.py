"""Browser-assisted, read-only readers for boards without a public API.

Ground rules this module enforces:
- Runs in JobPilot's own persistent browser profile, headed, at human pace. That profile is separate
  from your everyday Chrome; sign in to LinkedIn/Indeed there once (`jobpilot browser-login`).
- Never solves CAPTCHAs or bot challenges. If one is VISIBLE, it waits for you to deal with it.
- Never applies (no LinkedIn Easy Apply, no Indeed Apply). It only reads postings and follows them to
  the employer's own ATS, where JobPilot's normal approval-gated flow takes over.
- LinkedIn and Indeed restrict automated access in their terms. Keep `max_jobs` small, or use
  `jobpilot add-url` on postings you've opened yourself.

How links are found, in order of preference:
  1. links straight to an employer ATS (Greenhouse/Lever/Ashby): fetched over the public API
  2. links matching the board's job-page patterns (built-in + `browser.extra_link_patterns`)
  3. same-site links that look like a single job page (heuristic fallback)
Every search page logs what it saw, and a page that yields nothing is saved to data/debug/ so the
cause is visible instead of silent.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..models import Job
from .ats import CompanyBoards, fetch_single, resolve_ats_url


@dataclass
class BoardSpec:
    name: str
    hosts: tuple[str, ...]
    job_link: list[re.Pattern]
    login_wall: re.Pattern | None = None          # URL of a sign-in page this board redirects to
    login_hint: str = ""
    extra: list[re.Pattern] = field(default_factory=list)
    # Visit each job's own page on this board? Off for Cloudflare-protected boards: every extra page view
    # can trigger another check, so those are read from the search page (links + embedded/fetched data).
    follow_detail_pages: bool = True
    # Job titles open a pop-up instead of linking (TrueUp / Lenny's Jobs): read the pop-up instead.
    reads_dialogs: bool = False
    # The site's bot protection rejects automated browsers outright, so JobPilot doesn't drive it at all:
    # you browse it normally and import the saved page (`jobpilot import-page`).
    manual_only: bool = False
    manual_note: str = ""
    # Guess job links from URL shape when the patterns miss? Off where the job-link pattern is exact and search
    # pages look job-like (builtin.com/jobs/washington-dc).
    guess_links: bool = True
    # Read the site's own API responses for job data (HiringCafe/TrueUp search APIs)? LinkedIn and Indeed carry
    # nothing JobPilot uses there, and LinkedIn keeps connections open that never finish.
    read_api_responses: bool = True
    # Sites whose search isn't in the URL (TrueUp searches with a POST): JobPilot types the term into this box.
    # Write such searches as <page>#q=<term>, e.g. https://www.trueup.io/jobs#q=Forward Deployed Engineer
    search_box: str | None = None
    # A "Location" filter that opens a pop-up where you type a place and pick it (TrueUp). Searches pass places
    # as #q=<term>&loc=<place>|<place>, e.g. #q=Forward Deployed Engineer&loc=Washington, DC|Remote
    location_filter: str | None = None
    # Text in a job's details that means they're only shown to signed-in users
    details_locked: re.Pattern | None = None


BOARDS: dict[str, BoardSpec] = {
    "hiringcafe": BoardSpec(
        "hiringcafe", ("hiring.cafe", "hiringcafe.com"),
        [re.compile(r"(?:hiring\.cafe|hiringcafe\.com)/(?:viewjob|job)/[\w%-]{4,}")],
        follow_detail_pages=False, manual_only=True,
        manual_note="HiringCafe's Cloudflare check rejects automated browsers, so it's read from pages you save."),
    "lennysjobs": BoardSpec(            # Lenny's Jobs is built on TrueUp; its search redirects to trueup.io
        "lennysjobs", ("lennysjobs.com", "trueup.io"),
        [re.compile(r"(?:lennysjobs\.com|trueup\.io)/jobs?/[\w%-]+(?:/[\w%-]+)?(?:[?#]|$)")],
        follow_detail_pages=False, reads_dialogs=True,
        search_box='input[type="search"][placeholder^="Job title"]',
        location_filter='button[data-slot="popover-trigger"]:has-text("Search location")',
        login_hint="Sign in to TrueUp in the JobPilot browser window",
        details_locked=re.compile(r"\b(?:sign up|log ?in|create (?:a |your )?(?:free )?account|join now)\b.{0,40}"
                                  r"\b(?:to (?:see|view|apply|unlock)|for full)", re.I | re.S)),
    "linkedin": BoardSpec(
        "linkedin", ("linkedin.com",),
        [re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[\w%-]*-)?\d{6,}")],
        login_wall=re.compile(r"linkedin\.com/(?:authwall|login|checkpoint|uas/login|signup)"),
        login_hint="Sign in to LinkedIn in the JobPilot browser window", read_api_responses=False),
    # Built In: listings and full descriptions on builtin.com/job/<slug>/<id>. Its Apply button sends you to
    # the employer's careers site; when that's a Greenhouse/Lever/Ashby link, the ATS posting is used instead.
    "builtin": BoardSpec(
        "builtin", ("builtin.com",),
        [re.compile(r"builtin\.com/job/[\w%-]+/\d{5,}")],
        login_wall=re.compile(r"builtin\.com/auth/"),
        login_hint="Sign in to Built In in the JobPilot browser window", guess_links=False),
    # Wellfound (formerly AngelList Talent): startups apply mostly on Wellfound itself with your Wellfound
    # profile, so these jobs are tracked and tailored but you apply on Wellfound.
    "wellfound": BoardSpec(
        "wellfound", ("wellfound.com", "angel.co"),
        [re.compile(r"(?:wellfound\.com|angel\.co)/jobs/\d{5,}(?:-[\w%-]+)?")],
        login_wall=re.compile(r"wellfound\.com/(?:login|signup)"),
        login_hint="Sign in to Wellfound in the JobPilot browser window", guess_links=False),
    "indeed": BoardSpec(
        "indeed", ("indeed.com",),
        [re.compile(r"indeed\.com/(?:viewjob|rc/clk|pagead/clk)\?[^\s]*\bjk=\w+"),
         re.compile(r"indeed\.com/viewjob\?jk=\w+")],
        login_wall=re.compile(r"secure\.indeed\.com/(?:auth|account/login)"),
        login_hint="Sign in to Indeed in the JobPilot browser window", read_api_responses=False),
}

# Text a person would SEE on a challenge page. Matched against the title and visible text only:
# raw HTML of normal pages often includes "captcha"/"challenge" in scripts, which caused false waits.
CHALLENGE_TEXT = re.compile(
    r"verify you are (?:a )?human|checking (?:if the site connection is secure|your browser)|"
    r"just a moment\.\.\.|are you a robot|press (?:&|and) hold|security check|unusual traffic|"
    r"complete the security check|i'?m not a robot", re.I)

JOBLIKE_PATH = re.compile(r"/(?:jobs?|viewjob|positions?|postings?|careers?/[\w-]+|opening|role)s?/[^/?#]{4,}", re.I)
SEARCHLIKE_PATH = re.compile(r"/(?:search|filter|category|categories|companies|company|tags?|locations?)\b", re.I)

COLLECT_JS = r"""
() => {
  const out = [];
  for (const a of document.querySelectorAll('a[href], [data-jk], [data-job-id], [data-occludable-job-id]')) {
    out.push({
      href: a.href || '',
      text: (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 140),
      jk: a.getAttribute('data-jk') || '',
      li: a.getAttribute('data-job-id') || a.getAttribute('data-occludable-job-id') || '',
    });
  }
  return out;
}
"""

SCROLL_JS = r"""
() => {
  window.scrollTo(0, document.body.scrollHeight);
  let n = 0;
  for (const el of document.querySelectorAll('*')) {
    const s = getComputedStyle(el);
    if ((s.overflowY === 'auto' || s.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 40) {
      el.scrollTop = el.scrollHeight; n++;
    }
  }
  return n;
}
"""


# ---------------------------------------------------------------- helpers
def _pause(lo=1.5, hi=4.0):
    time.sleep(random.uniform(lo, hi))


def _visible_text(page) -> str:
    try:
        return f"{page.title()}\n{page.inner_text('body', timeout=5000)[:5000]}"
    except Exception:
        return page.title() or ""


def is_challenge(page) -> bool:
    return bool(CHALLENGE_TEXT.search(_visible_text(page)))


class RepeatedChallenge(RuntimeError):
    pass


@dataclass
class ChallengeGuard:
    """Counts verification checks you've cleared in one run. If the site asks again after you've passed
    once, it's re-checking the automated browser, and JobPilot stops instead of looping. It won't try
    to look less automated: that would be getting around the site's bot detection."""
    cleared: int = 0


def _wait_for_person(page, spec: BoardSpec, wait_s: int, log, guard: ChallengeGuard | None = None) -> None:
    """Wait while a visible challenge or a sign-in wall is showing. Never interacts with it."""
    def blocked():
        if spec.login_wall and spec.login_wall.search(page.url):
            return "login"
        return "challenge" if is_challenge(page) else None

    why = blocked()
    if not why:
        return
    if why == "challenge" and guard is not None and guard.cleared >= 1:
        raise RepeatedChallenge(
            f"{spec.name} asked for verification again after you passed it. The site keeps re-checking "
            f"automated browsers, so JobPilot stopped here. Browse it in your normal browser, save the "
            f"results page (Cmd+S), and run: jobpilot import-page <file.html> --board {spec.name}")
    msg = (spec.login_hint or f"Sign in to {spec.name}") if why == "login" else \
        "The site is showing a verification check. Please complete it"
    log(f"  [{spec.name}] {msg} (waiting up to {wait_s // 60} min)...")
    deadline = time.time() + wait_s
    while time.time() < deadline:
        time.sleep(3)
        if not blocked():
            if why == "challenge" and guard is not None:
                guard.cleared += 1
            page.wait_for_timeout(1500)
            return
    if why == "login":
        raise TimeoutError(f"{spec.name}: not signed in")
    raise TimeoutError(
        f"{spec.name}: verification not completed. If the check keeps coming back even after you click it, "
        f"the site is rejecting automated browsers. Browse it in your normal browser, save the results page, "
        f"and run: jobpilot import-page --latest --board {spec.name}")


def _load_all(page, rounds: int) -> int:
    """Let the SPA settle, then scroll the window AND inner scroll panels until no new links appear."""
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    last, stable = -1, 0
    more = re.compile(r"^\s*(?:load|show|see|view) more(?: jobs| results)?\s*$", re.I)
    for _ in range(rounds):
        page.evaluate(SCROLL_JS)
        page.wait_for_timeout(int(random.uniform(1200, 2200)))
        try:                                    # "Load more" buttons (Getro boards, YC): click, like a person
            btn = page.get_by_role("button", name=more).first
            if btn.count() and btn.is_visible():
                btn.click(timeout=3000)
                page.wait_for_timeout(int(random.uniform(1500, 2500)))
        except Exception:
            pass
        n = page.evaluate("() => document.querySelectorAll('a[href]').length")
        stable = stable + 1 if n == last else 0
        if stable >= 2:
            break
        last = n
    return max(last, 0)


def patterns_for(board: str, extra: dict[str, list[str]] | None = None) -> list[re.Pattern]:
    spec = BOARDS[board]
    return spec.job_link + [re.compile(p) for p in (extra or {}).get(board, [])]


_LI_ID = re.compile(r"/jobs/view/(?:[\w%-]*-)?(\d{6,})")


# Job pages at /companies/<company>/jobs/<id>-<title>: VC portfolio boards on Getro (Accel, Techstars, a16z...)
# and Consider (Sequoia...), Y Combinator, and many others.
PORTFOLIO_JOB = r"/companies/[\w.%-]+/jobs/[\w%-]+"


def ensure_board(board: str, urls: list[str] | tuple = ()) -> BoardSpec:
    """The reader for a board. Any name works: one JobPilot doesn't know is read with general rules, from
    the hosts of its URLs (company job pages at /companies/<company>/jobs/<id>, plus links straight to
    Greenhouse / Lever / Ashby, plus job-looking links on the same site)."""
    if board in BOARDS:
        return BOARDS[board]
    hosts = tuple(dict.fromkeys(urlparse(u).netloc.lower().removeprefix("www.") for u in urls if u))
    if not hosts:
        raise ValueError(f"{board}: give at least one URL so JobPilot knows which site to read")
    spec = BoardSpec(
        board, hosts,
        [re.compile(re.escape(h) + PORTFOLIO_JOB) for h in hosts],
        login_hint=f"Sign in to {hosts[0]} in the JobPilot browser window if it asks")
    BOARDS[board] = spec
    return spec


def canonical(board: str, url: str) -> str:
    """One URL per job, so tracking params and redirect forms don't create duplicates or unstable IDs."""
    url = url.split("#")[0]
    if re.search(PORTFOLIO_JOB, urlparse(url).path):      # company job pages: the path is the job
        url = url.split("?")[0]
    if board == "linkedin":
        m = _LI_ID.search(url)
        if m:
            return f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
    if board == "indeed":
        jk = (parse_qs(urlparse(url).query).get("jk") or [""])[0]
        if jk:
            return f"https://www.indeed.com/viewjob?jk={jk}"
    if board == "builtin":
        m = re.search(r"builtin\.com/job/([\w%-]+)/(\d{5,})", url)
        if m:
            return f"https://builtin.com/job/{m.group(1)}/{m.group(2)}"
    if board == "wellfound":                    # the page needs the slug: /jobs/<number>-<slug>
        m = re.search(r"(?:wellfound\.com|angel\.co)(/jobs/\d{5,}(?:-[\w%-]+)?)", url)
        if m:
            return f"https://wellfound.com{m.group(1)}"
    return url


def same_job_key(board: str, url: str) -> str:
    """What makes two links the same job (Wellfound: the number; its slug can differ, even read '-clone')."""
    if board == "wellfound":
        m = re.search(r"/jobs/(\d{5,})", url)
        if m:
            return f"wellfound:{m.group(1)}"
    return url


def classify_links(board: str, raw: list[dict], extra: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Split harvested anchors into ats / board / heuristic job links (canonical, deduped, order kept)."""
    spec = BOARDS[board]
    pats = patterns_for(board, extra)
    out: dict[str, list[str]] = {"ats": [], "board": [], "heuristic": []}
    seen: set[str] = set()

    def add(kind, url):
        url = canonical(board, url)
        key = same_job_key(board, url)
        if url and key not in seen:
            seen.add(key); out[kind].append(url)

    for a in raw:
        href = a.get("href") or ""
        if board == "indeed" and a.get("jk"):
            add("board", f"https://www.indeed.com/viewjob?jk={a['jk']}"); continue
        if board == "linkedin":
            jid = a.get("li") or (parse_qs(urlparse(href).query).get("currentJobId") or [""])[0]
            if jid.isdigit():
                add("board", f"https://www.linkedin.com/jobs/view/{jid}/"); continue
        if not href.startswith("http"):
            continue
        if resolve_ats_url(href):
            add("ats", href); continue
        if any(p.search(href) for p in pats):
            add("board", href); continue
        u = urlparse(href)
        if spec.guess_links and any(h in u.netloc for h in spec.hosts) and JOBLIKE_PATH.search(u.path) and not SEARCHLIKE_PATH.search(u.path):
            add("heuristic", href)
    return out


def link_shapes(raw: list[dict], top: int = 15) -> list[tuple[str, int]]:
    """Summarize anchors by host + path shape (digits/ids collapsed) for debugging."""
    shapes = Counter()
    for a in raw:
        u = urlparse(a.get("href") or "")
        if not u.netloc:
            continue
        path = re.sub(r"\d{3,}", "<n>", u.path)
        path = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27,}", "<uuid>", path)
        path = re.sub(r"/[\w-]{25,}", "/<slug>", path)
        shapes[f"{u.netloc}{path}"] += 1
    return shapes.most_common(top)


def save_debug(page, board: str, raw: list[dict], out_dir: Path, note: str = "") -> Path:
    d = out_dir / f"{board}-{datetime.now():%Y%m%d-%H%M%S}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(d / "page.png"), full_page=True)
    except Exception:
        pass
    (d / "page.html").write_text(page.content())
    (d / "links.tsv").write_text("\n".join(f"{a['href']}\t{a.get('jk','')}\t{a.get('li','')}\t{a['text']}"
                                           for a in raw))
    (d / "summary.json").write_text(json.dumps({
        "board": board, "url": page.url, "title": page.title(), "note": note, "anchors": len(raw),
        "link_shapes": link_shapes(raw, 25)}, indent=2))
    return d


class BrowserBusy(RuntimeError):
    pass


def check_profile_lock(profile_dir: Path) -> None:
    """Chrome allows one process per profile. If JobPilot's browser is still open (a run that was interrupted,
    `browser-login`, a form being filled), a second launch hangs instead of failing. Say so up front; clear the
    lock if the process that held it is gone."""
    import os
    import socket
    lock = Path(profile_dir) / "SingletonLock"
    if not lock.is_symlink():
        return
    host, _, pid = os.readlink(lock).rpartition("-")
    alive = False
    if pid.isdigit() and host.split(".")[0] == socket.gethostname().split(".")[0]:
        try:
            os.kill(int(pid), 0)
            alive = True
        except PermissionError:
            alive = True
        except OSError:
            alive = False
    if alive:
        raise BrowserBusy(
            f"JobPilot's browser is already open (Chrome process {pid}, using {profile_dir}). Close that Chrome "
            f"window (Cmd+Q in it), or run: kill {pid}   then try again.")
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):   # stale: the process is gone
        try:
            (Path(profile_dir) / name).unlink()
        except FileNotFoundError:
            pass


def split_search(url: str) -> tuple[str, str]:
    """'https://www.trueup.io/jobs#q=AI%20Architect' -> ('https://www.trueup.io/jobs', 'AI Architect')."""
    from urllib.parse import unquote_plus
    base, _, frag = url.partition("#")
    q = parse_qs(frag).get("q", [""])[0] if frag.startswith("q=") or "&q=" in frag else ""
    return (base, unquote_plus(q).strip()) if q else (url, "")


def search_places(url: str) -> list[str]:
    """Places to pick in a site's Location filter: '...#q=X&loc=Washington, DC|Remote' -> ['Washington, DC', 'Remote']."""
    frag = url.partition("#")[2]
    loc = parse_qs(frag).get("loc", [""])[0]
    return [p.strip() for p in loc.split("|") if p.strip()]


class FilterNotSet(RuntimeError):
    pass


def set_location_filter(page, spec: BoardSpec, places: list[str]) -> list[str]:
    """Open the site's Location pop-up and pick each place, as a person would. Returns the places picked.
    Raises FilterNotSet if the control isn't there or no option matches (results are then filtered by
    location afterwards instead)."""
    picked = []
    btn = page.locator(spec.location_filter).first
    try:
        btn.wait_for(state="visible", timeout=8000)
    except Exception:
        raise FilterNotSet("no Location filter button")
    for place in places:
        btn.click()
        pop = page.locator('[data-slot="popover-content"], [role="dialog"], [data-radix-popper-content-wrapper]').last
        try:
            pop.wait_for(state="visible", timeout=5000)
            box = pop.locator("input").first
            box.wait_for(state="visible", timeout=3000)
            box.fill("")
            box.type(place.split(",")[0], delay=random.randint(40, 90))
            page.wait_for_timeout(1200)                      # suggestions load
            opts = pop.locator('[role="option"], [cmdk-item], li, label')

            def norm(t: str) -> str:                         # "Washington D.C." ~ "Washington, DC"
                return " ".join(re.sub(r"[^a-z0-9 ]+", "", t.lower().replace(",", " ")).split())
            want = norm(place).split()
            matches = []
            for i in range(min(opts.count(), 25)):
                raw = (opts.nth(i).inner_text() or "").strip()
                text = norm(raw)
                if text and all(w in text.split() for w in want):
                    matches.append((text, opts.nth(i)))
            exact = [m for m in matches if m[0] == norm(place)]
            matches = exact + [m for m in matches if m not in exact]
            if place.lower() == "remote":               # US remote, not "Remote, Canada"
                us = [m for m in matches if re.search(r"\b(?:us|usa|united states)\b", m[0])]
                matches = us or [m for m in matches if m[0] in ("remote", "remote only", "anywhere")]
            choice = matches[0][1] if matches else None
            if choice is None:
                raise FilterNotSet(f"no option for {place!r}")
            # Options are rows with a checkbox on the left (TrueUp): tick it, unless it's already ticked
            target = choice
            try:
                cb = choice.locator('[role="checkbox"], input[type="checkbox"], button[data-slot="checkbox"]').first
                if cb.count():
                    state = (cb.get_attribute("aria-checked") or cb.get_attribute("data-state") or "").lower()
                    if state in ("true", "checked") or (cb.get_attribute("type") == "checkbox" and cb.is_checked()):
                        picked.append(place)
                        continue
                    target = cb
            except Exception:
                target = choice
            try:
                with page.expect_response(lambda r: r.request.method == "POST"
                                          and "json" in (r.headers.get("content-type") or ""), timeout=15000):
                    target.click()
            except Exception:
                page.wait_for_timeout(2500)
            picked.append(place)
        finally:
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)
    return picked


def open_search(page, url: str, spec: BoardSpec, wait_s: int, log, guard=None) -> None:
    """Go to a search page. For sites that search with a POST, type the term into the search box and wait
    for the results to come back."""
    base, term = split_search(url) if spec.search_box else (url, "")
    page.goto(base, wait_until="domcontentloaded", timeout=60000)
    _wait_for_person(page, spec, wait_s, log, guard)
    places = search_places(url) if spec.location_filter else []
    if places:
        try:
            picked = set_location_filter(page, spec, places)
            log(f"  [{spec.name}] location filter: {', '.join(picked)}")
        except Exception as e:
            if not getattr(open_search, "_warned", set()) & {spec.name}:
                open_search._warned = getattr(open_search, "_warned", set()) | {spec.name}
                log(f"  [{spec.name}] couldn't set the site's Location filter ({str(e)[:80]}); results are "
                    f"filtered by location afterwards instead. To help fix it: jobpilot debug-board {spec.name} "
                    f"'{url}' and open the Location box before pressing Enter")
    if not term:
        return
    box = page.locator(spec.search_box).first
    try:
        box.wait_for(state="visible", timeout=15000)
    except Exception:
        raise RuntimeError(f"couldn't find the search box ({spec.search_box}); the site may have changed. "
                           f"Run: jobpilot debug-board {spec.name} '{base}'")
    box.fill("")
    box.type(term, delay=random.randint(40, 90))           # typed like a person, at a person's pace
    try:
        with page.expect_response(lambda r: r.request.method == "POST"
                                  and "json" in (r.headers.get("content-type") or ""), timeout=20000):
            box.press("Enter")
    except Exception:
        page.wait_for_timeout(4000)                         # results may not come from a POST; give them time
    page.wait_for_timeout(1500)


def _launch(pw, settings, headless: bool):
    check_profile_lock(settings.browser_profile_dir)
    try:
        return pw.chromium.launch_persistent_context(
            str(settings.browser_profile_dir), headless=headless, slow_mo=100, timeout=60000,
            **settings.browser.launch_kwargs())
    except Exception as e:
        raise BrowserBusy(f"couldn't start the browser within a minute ({str(e).splitlines()[0][:160]}). If a "
                          f"JobPilot Chrome window is open, close it and try again.") from e


# ---------------------------------------------------------------- data embedded in pages
_ATS_URL = re.compile(r"https?://(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/[^\s\"'<>\\]+"
                      r"|https?://jobs(?:\.eu)?\.lever\.co/[^\s\"'<>\\]+"
                      r"|https?://jobs\.ashbyhq\.com/[^\s\"'<>\\]+")


def _unescape(text: str) -> str:
    return (text.replace("\\u002F", "/").replace("\\u002f", "/").replace("\\/", "/")
            .replace("&amp;", "&"))


def extract_ats_urls(text: str) -> list[str]:
    """Employer ATS posting URLs anywhere in HTML or JSON (escaped JSON included), deduped by posting."""
    seen, out = set(), []
    for u in _ATS_URL.findall(_unescape(text)):
        hit = resolve_ats_url(u)
        if hit and hit not in seen:
            seen.add(hit); out.append(u)
    return out


def extract_hits(text: str) -> list[dict]:
    """Search-index job records ("hits": [...]) embedded in a page or returned by its search calls.
    TrueUp/Lenny's Jobs ship the visible results this way."""
    out, seen = [], set()
    for m in re.finditer(r'"hits"\s*:\s*\[', text):
        i = m.end() - 1
        depth, in_str, esc = 0, False, False
        for j in range(i, len(text)):
            c = text[j]
            if in_str:
                if esc: esc = False
                elif c == "\\": esc = True
                elif c == '"': in_str = False
                continue
            if c == '"': in_str = True
            elif c == "[": depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    try:
                        arr = json.loads(text[i:j + 1])
                    except ValueError:
                        arr = []
                    for h in arr:
                        jid = isinstance(h, dict) and (h.get("job_id") or h.get("objectID"))
                        if jid and h.get("title") and jid not in seen:
                            seen.add(jid); out.append(h)
                    break
    return out


_APPLY_KEYS = ("apply_url", "applyUrl", "application_url", "applicationUrl", "job_url", "jobUrl")
_TITLE_KEYS = ("title", "job_title", "jobTitle", "name")
_COMPANY_KEYS = ("company_name", "companyName", "company", "employer", "organization", "name")
_DESC_KEYS = ("description", "description_text", "requirements_summary", "summary", "job_summary")


def _first_str(d: dict, keys) -> str:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _find(d, keys, depth=0):
    """First non-empty string under any of `keys`, searching nested dicts a few levels down."""
    if not isinstance(d, dict) or depth > 3:
        return ""
    v = _first_str(d, keys)
    if v:
        return v
    for child in d.values():
        if isinstance(child, dict):
            v = _find(child, keys, depth + 1)
            if v:
                return v
    return ""


def _company_of(d: dict) -> str:
    v = _first_str(d, ("company_name", "companyName"))
    if v:
        return v
    for k, child in d.items():
        if isinstance(child, dict) and "company" in k.lower():
            v = _first_str(child, ("name", "company_name"))
            if v:
                return v
        if isinstance(child, str) and k.lower() in ("company", "employer") and child.strip():
            return child.strip()
    for child in d.values():
        if isinstance(child, dict):
            v = _company_of(child)
            if v:
                return v
    return ""


def extract_json_blobs(html: str) -> list:
    """Parsed JSON from <script type="application/json"> and __NEXT_DATA__ blocks."""
    out = []
    for m in re.finditer(r'<script[^>]*(?:type="application/(?:ld\+)?json"|id="__NEXT_DATA__")[^>]*>([\s\S]*?)</script>',
                         html):
        try:
            out.append(json.loads(m.group(1)))
        except ValueError:
            pass
    return out


def extract_job_records(html: str) -> list[dict]:
    """Job-like records in a page's embedded data: any object with an apply URL and a title.
    Returns [{title, company, apply_url, description, location}], deduped by apply URL."""
    recs, seen = [], set()

    def walk(o, depth=0):
        if depth > 30:
            return
        if isinstance(o, dict):
            apply = _first_str(o, _APPLY_KEYS)
            if apply.startswith("http"):
                title = _find(o, _TITLE_KEYS[:3]) or _first_str(o, ("name",))
                if title and apply not in seen:
                    seen.add(apply)
                    recs.append({"title": title, "company": _company_of(o), "apply_url": apply,
                                 "description": _find(o, _DESC_KEYS), "location": _find(o, ("location",
                                 "formatted_workplace_location", "workplace_location", "job_location"))})
            for v in o.values():
                walk(v, depth + 1)
        elif isinstance(o, list):
            for v in o:
                walk(v, depth + 1)
    for blob in extract_json_blobs(html):
        walk(blob)
    return recs


def in_your_area(h: dict, settings) -> bool:
    """False only when a listing's own location clearly rules it out (same rule as discover's)."""
    loc = settings.targets.location
    if not (loc.enforce and settings.discovery.skip_out_of_area):
        return True
    from ..location import location_verdict
    text = h.get("location") or ""
    if isinstance(text, list):
        text = "; ".join(map(str, text))
    v, _ = location_verdict(str(text), None, loc.onsite_areas, loc.allow_us_remote, extra_home_states=loc.home_states)
    return v != "no"


def hit_to_job(h: dict, board: str, page_url: str, description: str = "", apply_url: str = "") -> Job:
    lo, hi = h.get("salary_range_min"), h.get("salary_range_max")
    salary = f"${lo:,.0f} - ${hi:,.0f}" if lo and hi else (f"${hi:,.0f}" if hi else "")
    facts = [h.get("business_description_short") or ""]
    facts += [d.get("text", "") for d in h.get("company_description_plus") or [] if isinstance(d, dict)]
    if h.get("description_tags"):
        facts.append("Skills: " + ", ".join(h["description_tags"]))
    desc = description or "\n".join(f for f in facts if f)
    loc = h.get("location") or ""
    return Job(source=board, external_id=str(h.get("job_id") or h.get("objectID")),
               company=h.get("company_name") or "Unknown", title=h["title"], location=loc,
               remote=("remote" in loc.lower()) or None, url=page_url, apply_url=apply_url,
               ats=None, description=desc, salary=salary, posted_at=h.get("updated_at") or "")


_STOP = {"and", "or", "of", "the", "lead", "senior", "staff", "principal", "head", "faculty", "ml/ai"}


def title_keywords(roles: list[str], extra: list[str] | None = None) -> list[str]:
    words = {w for r in roles for w in re.split(r"[^a-z0-9]+", r.lower()) if len(w) >= 2 and w not in _STOP}
    return sorted(words | {w.lower() for w in (extra or [])})


def title_matches(title: str, keywords: list[str]) -> bool:
    if not keywords:
        return True
    words = set(re.split(r"[^a-z0-9]+", title.lower()))
    return any((k in words) if " " not in k else (k in title.lower()) for k in keywords)


# ---------------------------------------------------------------- pop-up (dialog) reading
DIALOG = '[role="dialog"]'


def read_dialog(page, title: str, timeout_ms: int = 8000) -> tuple[str, list[str]] | None:
    """Click the job title that opens a pop-up, return (text, links) from the pop-up, then close it."""
    btn = page.locator('button[data-slot="dialog-trigger"], button[aria-haspopup="dialog"]', has_text=title).first
    if not btn.count():
        btn = page.get_by_role("button", name=title, exact=True).first
        if not btn.count():
            return None
    btn.scroll_into_view_if_needed(timeout=5000)
    btn.click()
    dlg = page.locator(DIALOG).last
    dlg.wait_for(state="visible", timeout=timeout_ms)
    page.wait_for_timeout(600)
    try:
        page.wait_for_load_state("networkidle", timeout=5000)
    except Exception:
        pass
    text = dlg.inner_text()[:20000]
    links = dlg.evaluate("d => [...d.querySelectorAll('a[href]')].map(a => a.href)")
    page.keyboard.press("Escape")
    try:
        dlg.wait_for(state="hidden", timeout=4000)
    except Exception:
        pass
    return text, links


# ---------------------------------------------------------------- main entry points
def collect(board: str, search_urls: list[str], settings, max_jobs: int = 25, headless: bool = False,
            log=print) -> list[Job]:
    from playwright.sync_api import sync_playwright

    spec = BOARDS[board]
    bcfg = settings.browser
    from ..discovery import title_fits
    roles, extra = settings.targets.roles, bcfg.title_keywords
    guard = ChallengeGuard()
    found: list[Job] = []
    found_keys: set[str] = set()

    def add(job: Job | None):
        if job and job.key not in found_keys and len(found) < max_jobs:
            found_keys.add(job.key); found.append(job)

    with sync_playwright() as pw:
        ctx = _launch(pw, settings, headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            responses: list = []

            def on_finished(req):
                # Only responses whose body has fully arrived: reading one that's still streaming blocks forever.
                if not spec.read_api_responses or len(responses) >= 80 or req.resource_type not in ("xhr", "fetch"):
                    return
                try:
                    r = req.response()
                except Exception:
                    return
                ct = (r.headers.get("content-type") or "") if r else ""
                if r and "json" in ct and "event-stream" not in ct:
                    responses.append(r)
            page.on("requestfinished", on_finished)
            links: dict[str, list[str]] = {"ats": [], "board": [], "heuristic": []}
            hits: list[tuple[dict, str]] = []
            current = ""
            for i, url in enumerate(search_urls, 1):
                responses.clear()
                try:
                    log(f"  [{board}] loading search {i}/{len(search_urls)}: {url[:90]}")
                    open_search(page, url, spec, bcfg.challenge_wait_s, log, guard)
                    current = url
                    log(f"  [{board}] scrolling the results...")
                    _load_all(page, bcfg.max_scroll_rounds)
                    _wait_for_person(page, spec, bcfg.challenge_wait_s, log, guard)
                    raw = page.evaluate(COLLECT_JS)
                    got = classify_links(board, raw, bcfg.extra_link_patterns)
                    # data the page carries or fetched: embedded JSON, search-API responses
                    blobs = [page.content()]
                    for r in list(responses):
                        try:
                            blobs.append(r.text())
                        except Exception:
                            pass
                    for b in blobs:
                        for u in extract_ats_urls(b):
                            if u not in got["ats"]:
                                got["ats"].append(u)
                    page_hits = [h for b in blobs for h in extract_hits(b)]
                    page_hits = list({str(h.get("job_id") or h.get("objectID")): h for h in page_hits}.values())
                    relevant = [h for h in page_hits if title_fits(h["title"], roles, extra)]
                    near = [h for h in relevant if in_your_area(h, settings)]
                    if len(near) < len(relevant):
                        log(f"  [{board}] {len(relevant) - len(near)} matching titles skipped: listed outside your locations")
                    relevant = near
                    hits += [(h, url) for h in relevant]
                    log(f"  [{board}] {page.title()[:50]!r}: {len(raw)} links -> {len(got['ats'])} ATS, "
                        f"{len(got['board'])} job pages, {len(got['heuristic'])} look-alike"
                        + (f"; {len(page_hits)} listed jobs, {len(relevant)} match your target titles"
                           if page_hits else ""))
                    if not (got["ats"] or got["board"] or got["heuristic"] or page_hits):
                        d = save_debug(page, board, raw, settings.debug_dir, "no job links or listings found")
                        log(f"  [{board}] nothing found. Saved page, screenshot and links to {d}")
                    elif page_hits and not relevant:
                        log(f"  [{board}] none of the {len(page_hits)} listed titles match your target roles. "
                            f"Narrow the search on the site and paste that URL into config.yaml.")
                    for k in links:
                        links[k] += [u for u in got[k] if u not in links[k]]
                except RepeatedChallenge as e:
                    log(f"  [{board}] {e}")
                    break
                except Exception as e:
                    log(f"  [{board}] {url[:80]}: {e}")

            # 1. direct ATS links: fetched over the public API, no page visit
            for u in links["ats"]:
                if len(found) >= max_jobs:
                    break
                ats, slug, jid = resolve_ats_url(u)
                job = fetch_single(ats, slug, jid)
                if job:
                    job.source = f"{board}>{ats}"
                    add(job)

            # 2. listings without links (TrueUp): first the same job on the employer's own Greenhouse / Lever /
            #    Ashby board (public API, no sign-in), then the title's pop-up on the site
            locked_warned = False
            boards = CompanyBoards()
            via_board = 0
            for h, page_url in hits:
                if len(found) >= max_jobs:
                    break
                job = None
                if h.get("company_name"):
                    try:
                        job = boards.match(h["company_name"], h["title"], h.get("normalized_domain") or "")
                    except Exception:
                        job = None
                    if job:
                        job.source = f"{board}>{job.ats}"
                        via_board += 1
                if not job and spec.reads_dialogs:
                    try:
                        if current != page_url:
                            open_search(page, page_url, spec, bcfg.challenge_wait_s, log, guard)
                            current = page_url
                            _load_all(page, 2)
                        _pause(0.8, 2.0)
                        got_dialog = read_dialog(page, h["title"])
                        if got_dialog and spec.details_locked and not any(resolve_ats_url(l) for l in got_dialog[1]) \
                                and spec.details_locked.search(got_dialog[0]):
                            if not locked_warned:
                                log(f"  [{board}] job details are only shown to signed-in users. Jobs whose company "
                                    f"has a Greenhouse, Lever or Ashby board are taken from there; for the others "
                                    f"JobPilot keeps the title and company only (open them with add-url if they "
                                    f"look right)")
                                locked_warned = True
                            got_dialog = None
                        if got_dialog:
                            text, dlinks = got_dialog
                            ats_link = next((l for l in dlinks if resolve_ats_url(l)), None)
                            if ats_link:
                                job = fetch_single(*resolve_ats_url(ats_link), h.get("company_name") or "")
                                if job:
                                    job.source = f"{board}>{job.ats}"
                            if not job:
                                apply = next((l for l in dlinks if "apply" in l.lower()
                                              or not any(x in urlparse(l).netloc for x in spec.hosts)), "")
                                job = hit_to_job(h, board, page_url, text, apply)
                    except Exception as e:
                        log(f"  [{board}] couldn't open {h['title'][:50]!r}: {e}")
                add(job or hit_to_job(h, board, page_url))
            if hits and spec.reads_dialogs:
                log(f"  [{board}] {via_board} of {min(len(hits), max_jobs)} listings matched to the employer's own "
                    f"job board")

            # 3. the board's own job pages (only where the board doesn't re-check every page view)
            queue = links["board"] or links["heuristic"]       # heuristic only if the patterns found nothing
            if queue and not spec.follow_detail_pages:
                log(f"  [{board}] skipping {len(queue)} {board} job pages (each visit can trigger another "
                    f"verification); their employer links were taken from the search page instead")
                queue = []
            todo = min(len(queue), max_jobs - len(found))
            if todo > 0:
                log(f"  [{board}] reading up to {todo} job pages...")
            for n, link in enumerate(queue, 1):
                if len(found) >= max_jobs:
                    break
                if n % 5 == 1:
                    log(f"  [{board}] job page {n}/{len(queue)}, {len(found)} kept so far")
                _pause()
                try:
                    add(_read_posting(page, link, spec, bcfg.challenge_wait_s, log, guard))
                except RepeatedChallenge as e:
                    log(f"  [{board}] {e}")
                    break
                except Exception as e:      # keep going; one bad page shouldn't sink the run
                    log(f"  [{board}] skipped {link[:80]}: {e}")
        finally:                      # never leave JobPilot's Chrome holding the profile
            ctx.close()
    return found


def latest_saved_page(folder: Path | None = None, max_age_h: float = 24) -> Path | None:
    """Newest .html/.htm file in your Downloads folder (saved within `max_age_h` hours)."""
    folder = folder or Path.home() / "Downloads"
    cands = [p for p in folder.glob("*.htm*") if p.is_file() and time.time() - p.stat().st_mtime < max_age_h * 3600]
    return max(cands, key=lambda p: p.stat().st_mtime) if cands else None


def import_page(path: Path, board: str | None, settings, log=print) -> list[Job]:
    """Read jobs from a results page you saved from your normal browser (File > Save Page As).
    Use this when a site blocks the automated browser: nothing is fetched from the board itself.
    Employer postings on Greenhouse/Lever/Ashby are fetched over their public APIs; other job records
    in the page (Workday and the rest) are kept as manual-apply entries."""
    text = Path(path).read_text(errors="ignore")
    source = board or "import"
    from ..discovery import title_fits
    roles, extra = settings.targets.roles, settings.browser.title_keywords
    jobs: list[Job] = []
    keys: set[str] = set()

    def add(job):
        if job and job.key not in keys:
            keys.add(job.key); jobs.append(job)

    ats_urls = extract_ats_urls(text)
    ats_hits = {resolve_ats_url(u) for u in ats_urls}
    n_ats = 0
    for u in ats_urls:
        ats, slug, jid = resolve_ats_url(u)
        job = fetch_single(ats, slug, jid)
        if job:
            job.source = f"{source}>{ats}"
            add(job); n_ats += 1

    records = [r for r in extract_job_records(text) if not resolve_ats_url(r["apply_url"])
               or resolve_ats_url(r["apply_url"]) not in ats_hits]
    rel_records = [r for r in records if title_fits(r["title"], roles, extra)]
    for r in rel_records:
        if resolve_ats_url(r["apply_url"]):
            continue                      # an ATS record whose API fetch failed: covered above
        add(Job(source=source, external_id=hashlib.sha1(r["apply_url"].encode()).hexdigest()[:16],
                company=r["company"] or "Unknown", title=r["title"], location=r["location"],
                url=r["apply_url"], apply_url=r["apply_url"], ats=None,
                description=r["description"] or f"{r['title']} at {r['company']}"))

    hits = extract_hits(text)
    relevant = [h for h in hits if title_fits(h["title"], roles, extra) and in_your_area(h, settings)]
    m = re.search(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', text)
    page_url = m.group(1) if m else f"file://{Path(path).resolve()}"
    boards, via_board = CompanyBoards(), 0
    for h in relevant:
        job = None
        if h.get("company_name"):
            try:
                job = boards.match(h["company_name"], h["title"], h.get("normalized_domain") or "")
            except Exception:
                job = None
        if job:
            job.source = f"{source}>{job.ats}"
            via_board += 1
        add(job or hit_to_job(h, source, page_url))
    if relevant:
        log(f"  {via_board} of {len(relevant)} listings matched to the employer's own job board")

    log(f"  {Path(path).name}: {n_ats} employer postings fetched (Greenhouse/Lever/Ashby), "
        f"{len(rel_records)} of {len(records)} other job records and {len(relevant)} of {len(hits)} listings "
        f"match your target titles")
    if not jobs:
        log("  Nothing found. Save the page after the results have loaded (scroll to load more first); "
            "\"Webpage, Complete\" keeps what's on screen.")
    return jobs


def _read_posting(page, link: str, spec: BoardSpec, wait_s: int = 300, log=print,
                  guard: ChallengeGuard | None = None) -> Job | None:
    page.goto(link, wait_until="domcontentloaded", timeout=60000)
    _wait_for_person(page, spec, wait_s, log, guard)
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass
    hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
    ats_link = next((h for h in hrefs if resolve_ats_url(h)), None)

    title = _guess_title(page)
    company = _guess_company(page) or ""
    if re.search(r"\b(?:page not found|404|not found|no longer (?:available|accepting)|job (?:has been )?closed)\b",
                 title, re.I):
        log(f"  [{spec.name}] {link[:80]}: {title!r}, skipped")
        return None

    if ats_link:                                   # best case: hand off to the canonical ATS posting
        ats, slug, jid = resolve_ats_url(ats_link)
        job = fetch_single(ats, slug, jid, company)
        if job:
            job.source = f"{spec.name}>{ats}"
            return job

    body = page.inner_text("body")[:20000]
    if len(body.strip()) < 200:
        return None
    outbound = next((h for h in hrefs if "apply" in h.lower() and not any(x in h for x in spec.hosts)), "")
    return Job(
        source=spec.name, external_id=hashlib.sha1(link.encode()).hexdigest()[:16], company=company or "Unknown",
        title=title or "Untitled", url=link, apply_url=outbound, ats=None, description=body,
    )


def _guess_title(page) -> str:
    for sel in ["h1", '[data-testid*="title" i]', ".job-title", ".jobsearch-JobInfoHeader-title"]:
        try:
            el = page.query_selector(sel)
            if el:
                t = el.inner_text().strip()
                if 3 < len(t) < 160:
                    return t
        except Exception:
            pass
    return (page.title() or "").split("|")[0].split(" - ")[0].strip()


def _guess_company(page) -> str | None:
    for sel in ['[data-testid*="company" i]', '.company-name', '.job-details-jobs-unified-top-card__company-name',
                '[data-company-name]', 'a[href*="/company/"]', 'meta[property="og:site_name"]']:
        try:
            el = page.query_selector(sel)
            if el:
                v = el.get_attribute("content") if sel.startswith("meta") else el.inner_text()
                if v and len(v.strip()) < 80:
                    return v.strip()
        except Exception:
            pass
    return None


def debug_board(board: str, url: str, settings, log=print, wait_for_enter=input) -> Path:
    """Open a board page in the JobPilot browser, let you get it into the state you'd expect
    (signed in, results visible), then save everything the reader sees and show what it would match."""
    from playwright.sync_api import sync_playwright
    spec = BOARDS[board]
    with sync_playwright() as pw:
        ctx = _launch(pw, settings, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        open_search(page, url, spec, settings.browser.challenge_wait_s, log)      # types #q= searches too
        wait_for_enter("Get the page showing results (sign in / clear checks if needed), then press Enter here... ")
        _load_all(page, settings.browser.max_scroll_rounds)
        raw = page.evaluate(COLLECT_JS)
        got = classify_links(board, raw, settings.browser.extra_link_patterns)
        d = save_debug(page, board, raw, settings.debug_dir, "manual debug")
        log(f"URL now: {page.url}\nChallenge visible: {is_challenge(page)}  "
            f"Sign-in wall: {bool(spec.login_wall and spec.login_wall.search(page.url))}")
        log(f"{len(raw)} links -> {len(got['ats'])} ATS, {len(got['board'])} job pages, "
            f"{len(got['heuristic'])} look-alike")
        for k in ("ats", "board", "heuristic"):
            for u in got[k][:5]:
                log(f"  {k:9} {u[:110]}")
        log("Most common link shapes on the page:")
        for shape, n in link_shapes(raw):
            log(f"  {n:4}  {shape[:110]}")
        ctx.close()
    log(f"Saved to {d}")
    return d


def browser_login(settings, urls: list[str], wait_for_enter=input) -> None:
    """Open JobPilot's browser profile so you can sign in once; the session persists for later runs."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = _launch(pw, settings, headless=False)
        for i, u in enumerate(urls):
            page = ctx.pages[0] if (i == 0 and ctx.pages) else ctx.new_page()
            page.goto(u)
        wait_for_enter("Sign in on each tab, then press Enter here to save and close... ")
        ctx.close()


def import_url(url: str, settings, headless: bool = False, log=print) -> Job | None:
    """Import a single posting URL from anywhere. ATS links are fetched over the API; others via the browser."""
    hit = resolve_ats_url(url)
    if hit:
        return fetch_single(*hit)
    board = next((b for b in BOARDS if any(p.search(url) for p in BOARDS[b].job_link)
                  or any(h in urlparse(url).netloc for h in BOARDS[b].hosts)), None)
    spec = BOARDS[board] if board else BoardSpec("manual", (urlparse(url).netloc,), [])
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = _launch(pw, settings, headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            return _read_posting(page, url, spec, settings.browser.challenge_wait_s, log)
        finally:
            ctx.close()

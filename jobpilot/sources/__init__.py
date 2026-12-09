from __future__ import annotations

import httpx

from ..config import Settings
from ..db import Tracker
from ..location import location_verdict
from ..models import Job
from .ats import FETCHERS, TIMEOUT, UA, find_board


def _read_board(name: str, ats: str, slug: str, tracker: Tracker, client, keep, counts, log,
                followed: bool = False):
    """Read one company's ATS board. Returns True when done, False if a followed board is gone for good, or
    (ats, slug) when a followed board moved or was renamed and was read at its new place."""
    from ..liveness import sweep_board
    try:
        jobs = FETCHERS[ats](slug, name, client)
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 404:
            log(f"  {name} ({ats}/{slug}): HTTP {e.response.status_code}; skipped this run")
            return True
        elsewhere = find_board(name, slug, client, skip=(ats, slug))
        if followed:
            if elsewhere:
                a2, s2, _ = max(elsewhere, key=lambda h: h[2])
                log(f"  {name}: board moved from {ats}/{slug} to {a2}/{s2}; following it there")
                _read_board(name, a2, s2, tracker, client, keep, counts, log, followed=True)
                return (a2, s2)
            log(f"  {name}: its {ats} board is gone (404) and isn't on Greenhouse, Lever or Ashby under a "
                f"similar name; unfollowed")
            return False
        if elsewhere:
            a2, s2, n = elsewhere[0]
            log(f"  {name}: no board at {ats}/{slug} anymore; it's on {a2}/{s2} ({n} open). "
                f"In config.yaml set:  - {{name: {name}, ats: {a2}, slug: {s2}}}")
        else:
            log(f"  {name}: no public {ats} board at '{slug}' (404), and none found on Greenhouse, "
                f"Lever or Ashby under similar names. Check the company's careers page for the right "
                f"board, or remove it from companies")
        return True
    except httpx.HTTPError as e:
        log(f"  {name} ({ats}/{slug}): {e}")
        return True
    kept = [j for j in jobs if keep(j)]
    new = sum(tracker.upsert_job(j) for j in kept)
    counts[f"{ats}:{name}"] = new
    closed = sweep_board(tracker, ats, slug, {j.external_id for j in jobs}, log)   # all listed jobs count as open
    away = len(jobs) - len(kept)
    log(f"  {name}{' (followed)' if followed else ''}: {len(jobs)} open, {new} new"
        + (f", {away} outside your locations or excluded" if away else "")
        + (f", {closed} closed since last time" if closed else ""))
    return True


def discover(settings: Settings, tracker: Tracker, include_browser: bool = False,
             browser_max_jobs: int = 25, log=print) -> dict[str, int]:
    """Pull from every source and upsert into the tracker. Returns counts of new jobs per source.
    Sources: your companies (a starting list), boards JobPilot follows because a relevant job turned up there,
    and (with include_browser) job sites searched by your roles and locations. Tracked jobs that have
    disappeared from a company's board are marked closed."""
    from ..discovery import board_urls, follow_found_boards, load_followed, save_followed
    counts: dict[str, int] = {}
    excluded = {c.lower() for c in settings.targets.exclude_companies}

    loc = settings.targets.location
    skip_area = loc.enforce and settings.discovery.skip_out_of_area
    skipped = {"area": 0}

    def keep(j: Job) -> bool:
        """Store a job only if it could be yours: not an excluded company, and (unless the posting is
        already tracked) not clearly outside your locations. 'Unclear' locations are kept for Claude."""
        if j.company.lower() in excluded:
            return False
        if skip_area:
            v, _ = location_verdict(j.location, j.remote, loc.onsite_areas, loc.allow_us_remote, j.description,
                                    loc.home_states)
            if v == "no" and not tracker.has_job(j.key):
                skipped["area"] += 1
                return False
        return True

    def read_followed(boards, client):
        gone, moved = [], {}
        for b in boards:
            if b.get("muted") or b["name"].lower() in excluded:
                continue
            res = _read_board(b["name"], b["ats"], b["slug"], tracker, client, keep, counts, log, followed=True)
            if res is False:
                gone.append((b["ats"], b["slug"]))
            elif isinstance(res, tuple):
                moved[(b["ats"], b["slug"])] = res
        if gone or moved:
            out = []
            for b in load_followed(settings):
                k = (b["ats"], b["slug"])
                if k in gone:
                    continue
                if k in moved:
                    b = {**b, "ats": moved[k][0], "slug": moved[k][1]}
                out.append(b)
            save_followed(settings, out)

    with httpx.Client(headers=UA, timeout=TIMEOUT, follow_redirects=True) as client:
        for co in settings.companies:
            if co.name.lower() not in excluded:
                _read_board(co.name, co.ats, co.slug, tracker, client, keep, counts, log)
        follow_found_boards(settings, tracker, log)          # finds from earlier runs, add-url, imports
        read_followed(load_followed(settings), client)

        if include_browser:
            from .browser_boards import BOARDS, BrowserBusy, collect, ensure_board
            for board, urls in board_urls(settings).items():
                if board not in BOARDS:
                    try:
                        spec = ensure_board(board, urls)
                    except ValueError as e:
                        log(f"  {e}")
                        continue
                    log(f"  {board}: read with general rules for {', '.join(spec.hosts)}")
                if BOARDS[board].manual_only:
                    log(f"  {board}: skipped. {BOARDS[board].manual_note} Save a results page in your browser, "
                        f"then: jobpilot import-page --latest --board {board}")
                    continue
                log(f"  {board}: opening browser (read-only), {len(urls)} searches...")
                try:
                    jobs = collect(board, urls, settings, max_jobs=browser_max_jobs,
                                   headless=settings.submission.headless, log=log)
                except BrowserBusy as e:
                    log(f"  {board}: {e}")
                    break                              # the same for every board: stop here
                except Exception as e:
                    log(f"  {board}: {e}")
                    continue
                kept = [j for j in jobs if keep(j)]
                new = sum(tracker.upsert_job(j) for j in kept)
                counts[board] = new
                log(f"  {board}: {len(jobs)} read, {new} new"
                    + (f", {len(jobs) - len(kept)} outside your locations or excluded" if len(kept) < len(jobs) else ""))
            read_followed(follow_found_boards(settings, tracker, log), client)   # read new ones right away
    if skipped["area"]:
        log(f"  {skipped['area']} postings not stored: their listed location is outside your areas and isn't US "
            f"remote. They're checked again every run, so a change to targets.location brings them in.")
    return counts

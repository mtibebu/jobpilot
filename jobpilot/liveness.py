"""Is a posting still open?

Three places use this:
  - discover: a company's board lists every open job, so tracked jobs missing from it are closed (no extra calls)
  - before tailoring and before submitting: one live check for that job
  - `jobpilot check-open` and the scheduled run: your shortlist and in-progress jobs

Greenhouse, Lever and Ashby answer definitively through their public APIs. Other pages are only marked
closed on a clear signal (HTTP 404/410 or an explicit "no longer accepting applications" message); anything
else is "unknown" and left alone.
"""
from __future__ import annotations

import re

import httpx

from .db import Tracker
from .models import Job, Status
from .sources.ats import ASHBY, GREENHOUSE_ONE, LEVER_ONE, TIMEOUT, UA

ACTIVE = [Status.DISCOVERED, Status.SHORTLISTED, Status.TAILORED, Status.PENDING_APPROVAL, Status.APPROVED]
IN_PLAY = [Status.SHORTLISTED, Status.TAILORED, Status.PENDING_APPROVAL, Status.APPROVED]

CLOSED_TEXT = re.compile(
    r"no longer accepting applications|(?:job|position|posting|role)\s+(?:is\s+)?no longer (?:available|open|active)|"
    r"this (?:job|position|posting|role) (?:has been|was) (?:filled|closed|removed)|"
    r"(?:job|position|posting) (?:has )?(?:expired|closed)\b|job not found|page you(?:'re| are) looking for "
    r"(?:doesn't|does not|can't|cannot) (?:exist|be found)", re.I)


class Checker:
    """Caches Ashby board listings per company within one run."""

    def __init__(self, client: httpx.Client | None = None):
        self.client = client or httpx.Client(headers=UA, timeout=TIMEOUT, follow_redirects=True)
        self._ashby: dict[str, set[str] | None] = {}

    def is_open(self, job: Job) -> tuple[bool | None, str]:
        """(True, why) open / (False, why) closed / (None, why) couldn't tell."""
        try:
            if job.ats in ("greenhouse", "lever", "ashby") and "/" in job.external_id:
                slug, jid = job.external_id.split("/", 1)
                if job.ats == "greenhouse":
                    return self._status(self.client.get(GREENHOUSE_ONE.format(slug=slug, id=jid)), "Greenhouse")
                if job.ats == "lever":
                    return self._status(self.client.get(LEVER_ONE.format(slug=slug, id=jid),
                                                        params={"mode": "json"}), "Lever")
                ids = self._ashby_ids(slug)
                if ids is None:
                    return None, "Ashby board unavailable"
                return (True, "listed on Ashby") if jid in ids else (False, "no longer on the company's Ashby board")
            if job.url.startswith("http"):
                r = self.client.get(job.url)
                if r.status_code in (404, 410):
                    return False, f"posting page returns {r.status_code}"
                if r.status_code == 200 and CLOSED_TEXT.search(r.text[:200000]):
                    return False, f"posting says \"{CLOSED_TEXT.search(r.text).group(0)}\""
                return None, "can't confirm from this site"
        except httpx.HTTPError as e:
            return None, f"check failed ({type(e).__name__})"
        return None, "no link to check"

    @staticmethod
    def _status(r: httpx.Response, name: str) -> tuple[bool | None, str]:
        if r.status_code == 200:
            return True, f"open on {name}"
        if r.status_code in (404, 410):
            return False, f"removed from the company's {name} board"
        return None, f"{name} answered {r.status_code}"

    def _ashby_ids(self, slug: str) -> set[str] | None:
        if slug not in self._ashby:
            try:
                r = self.client.get(ASHBY.format(slug=slug))
                r.raise_for_status()
                self._ashby[slug] = {j["id"] for j in r.json().get("jobs", []) if j.get("isListed") is not False}
            except (httpx.HTTPError, ValueError):
                self._ashby[slug] = None
        return self._ashby[slug]


def mark_closed(tracker: Tracker, key: str, why: str) -> bool:
    _, status = tracker.get_job(key)
    if status in ACTIVE:
        tracker.set_status(key, Status.CLOSED, why)
        return True
    return False


def ensure_open(tracker: Tracker, key: str, checker: Checker | None = None) -> tuple[bool | None, str]:
    """Check one job now; marks it closed if it is. Returns the check result."""
    job, _ = tracker.get_job(key)
    ok, why = (checker or Checker()).is_open(job)
    if ok is False:
        mark_closed(tracker, key, why)
    return ok, why


def sweep_board(tracker: Tracker, ats: str, slug: str, open_ids: set[str], log=print) -> int:
    """After fetching a company's full board: close tracked jobs from it that aren't listed any more."""
    tracked = tracker.ats_jobs(ats, slug, ACTIVE)
    if not tracked:
        return 0
    if not open_ids:
        log(f"  {slug}: the board returned no jobs; not closing {len(tracked)} tracked ones (check the slug)")
        return 0
    n = 0
    for row in tracked:
        if row["external_id"] not in open_ids:
            tracker.set_status(row["key"], Status.CLOSED, f"no longer on the company's {ats.title()} board")
            n += 1
    return n


def check_tracked(tracker: Tracker, statuses: list[Status] | None = None, checker: Checker | None = None,
                  log=print) -> dict[str, int]:
    checker = checker or Checker()
    counts = {"open": 0, "closed": 0, "unknown": 0}
    for row in tracker.list_jobs(statuses or IN_PLAY, limit=100000):
        ok, why = ensure_open(tracker, row["key"], checker)
        if ok is False:
            counts["closed"] += 1
            log(f"  closed   {row['company'][:20]:<20} {row['title'][:50]:<50} {why}")
        elif ok is None:
            counts["unknown"] += 1
            log(f"  unknown  {row['company'][:20]:<20} {row['title'][:50]:<50} {why}")
        else:
            counts["open"] += 1
    return counts

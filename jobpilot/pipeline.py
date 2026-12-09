"""Fixed pipeline that works on either LLM backend:
discover -> match -> tailor the top N -> prepare forms -> queue for your approval.

Same end state as `jobpilot agent`, without the API tool-calling loop. Nothing is approved or submitted.
"""
from __future__ import annotations

from .config import Settings
from .db import Tracker
from .matching import run_matching
from .models import Status
from .profile import load_profile
from .sources import discover
from . import approval
from .llm import UsageLimitError


def run(settings: Settings, tracker: Tracker, max_tailor: int = 5, include_browser: bool = False,
        skip_discover: bool = False, log=print) -> dict:
    from .submit.forms import SUPPORTED, prepare
    from .tailor import PostingClosed, build_packet

    from . import llm
    llm.check_consent()                 # the run scores and tailors: stop before anything is sent
    profile = load_profile(settings.profile_path)
    report: dict = {"queued": [], "needs_you": [], "manual_apply": [], "errors": [], "closed": []}

    if not skip_discover:
        log("Discovering...")
        new = discover(settings, tracker, include_browser=include_browser, log=log)
        report["new_jobs"] = sum(new.values())

    log("Matching...")
    report["match"] = run_matching(settings, tracker, profile, log=log)
    if report["match"].get("stopped_for_limit"):
        report["stopped_for_limit"] = True
        log("Skipping tailoring until the usage limit resets.")
        return report

    shortlist = tracker.list_jobs([Status.SHORTLISTED], limit=max_tailor * 4)   # ordered by rank
    for row in shortlist:
        if len(report["queued"]) + len(report["needs_you"]) >= max_tailor:
            break
        key = row["key"]
        label = f"{row['company']} — {row['title']}"
        try:
            log(f"Tailoring {label}...")
            _, packet, _ = build_packet(key, settings, tracker, profile)
            job, _ = tracker.get_job(key)
            if job.ats in SUPPORTED:
                log(f"  reading the {job.ats} form...")
                try:
                    packet = prepare(key, settings, tracker, profile)
                except UsageLimitError:
                    raise
                except Exception as e:          # form unreadable: still queue the documents
                    log(f"  form not prepared ({e}); you can apply manually")
                    report["manual_apply"].append(label)
            else:
                report["manual_apply"].append(label)
            approval.request(tracker, key)
            (report["needs_you"] if packet.blockers() else report["queued"]).append(
                {"job": label, "key": key, "rank": row["rank"], "blockers": packet.blockers()})
        except PostingClosed as e:
            report["closed"].append(label)
            log(f"  skipped: {e}")
        except UsageLimitError as e:
            report["stopped_for_limit"] = True
            log(f"  Usage limit reached while tailoring {label}"
                + (f" (resets {e.reset_hint})" if e.reset_hint else "") + ". Run again after it resets.")
            break
        except Exception as e:
            report["errors"].append({"job": label, "error": str(e)})
            log(f"  ! {e}")
    return report

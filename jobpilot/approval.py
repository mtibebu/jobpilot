"""The confirmation gate. Enforced in code, not in prompts.

An approval binds to the SHA-256 of the exact packet (resume text, cover letter, form answers, field plan)
plus the resume file bytes. Submission recomputes that hash from what's on disk and refuses unless it
matches an unconsumed human approval for that job. Approvals are single-use. Any edit or re-tailor
produces a new hash, so a stale approval can never authorize changed content.
"""
from __future__ import annotations

from pathlib import Path

from .db import Tracker
from .models import Status, TailoredPacket


class ApprovalError(RuntimeError):
    pass


def request(tracker: Tracker, job_key: str) -> TailoredPacket:
    latest = tracker.latest_packet(job_key)
    if not latest:
        raise ApprovalError("no packet yet; tailor first")
    _, packet, _, _ = latest
    _, status = tracker.get_job(job_key)
    if status == Status.TAILORED:
        tracker.set_status(job_key, Status.PENDING_APPROVAL, "awaiting your review")
    elif status != Status.PENDING_APPROVAL:
        raise ApprovalError(f"job is {status.value}")
    return packet


def _current(tracker: Tracker, job_key: str):
    latest = tracker.latest_packet(job_key)
    if not latest:
        raise ApprovalError("no packet")
    pid, packet, resume_file, stored_hash = latest
    data = Path(resume_file).read_bytes() if resume_file and Path(resume_file).exists() else b""
    live_hash = packet.content_hash(data)
    if live_hash != stored_hash:
        raise ApprovalError("packet files changed on disk since they were generated; re-run tailor/prepare")
    return pid, packet, resume_file, live_hash


def approve(tracker: Tracker, job_key: str, expected_hash: str, note: str = "", decided_by: str = "human") -> int:
    """`expected_hash` is the hash the human was shown, so they approve what they actually reviewed."""
    _, status = tracker.get_job(job_key)
    if status != Status.PENDING_APPROVAL:
        raise ApprovalError(f"job is {status.value}, not pending_approval")
    pid, packet, _, live_hash = _current(tracker, job_key)
    if expected_hash != live_hash:
        raise ApprovalError("the packet changed after you reviewed it; review again")
    if packet.blockers():
        raise ApprovalError("cannot approve:\n  - " + "\n  - ".join(packet.blockers()))
    aid = tracker.record_decision(job_key, pid, live_hash, True, note, decided_by)
    tracker.set_status(job_key, Status.APPROVED, f"approval {aid} hash {live_hash[:12]}")
    return aid


def reject(tracker: Tracker, job_key: str, note: str = "") -> None:
    pid, _, _, live_hash = _current(tracker, job_key)
    tracker.record_decision(job_key, pid, live_hash, False, note)
    tracker.set_status(job_key, Status.REJECTED_BY_ME, note)


def authorize_submission(tracker: Tracker, job_key: str) -> tuple[int, TailoredPacket, str]:
    """Called immediately before any submit. Returns (approval_id, packet, resume_file) or raises."""
    _, status = tracker.get_job(job_key)
    if status != Status.APPROVED:
        raise ApprovalError(f"not approved (status: {status.value})")
    _, packet, resume_file, live_hash = _current(tracker, job_key)
    aid = tracker.find_unconsumed_approval(job_key, live_hash)
    if aid is None:
        raise ApprovalError("no unused human approval matches the current packet")
    return aid, packet, resume_file

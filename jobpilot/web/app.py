"""Local dashboard: pipeline view, packet review, approvals and status tracking.

Binds to 127.0.0.1. Every state-changing POST needs the per-process CSRF token, and approval posts the
content hash shown on the page, so you approve exactly what you read.
"""
from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .. import approval
from ..config import Settings
from ..db import Tracker
from ..models import DROPPABLE, NEEDS_INPUT, Status, TRANSITIONS

COLUMNS = [
    ("Shortlist", [Status.SHORTLISTED]),
    ("Needs review", [Status.TAILORED, Status.PENDING_APPROVAL]),
    ("Approved", [Status.APPROVED]),
    ("Applied", [Status.SUBMITTED]),
    ("Interviewing", [Status.INTERVIEWING]),
    ("Offer", [Status.OFFER]),
]


def create_app(settings: Settings, tracker: Tracker) -> FastAPI:
    app = FastAPI(title="JobPilot")
    tpl = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
    csrf = secrets.token_urlsafe(24)

    def check(token: str):
        if not secrets.compare_digest(token, csrf):
            raise HTTPException(403, "bad token")

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        cols = [(name, tracker.list_jobs(sts, 200)) for name, sts in COLUMNS]
        return tpl.TemplateResponse(request, "index.html", {"cols": cols, "stats": tracker.stats(),
                                                            "events": tracker.events(None, 25)})

    @app.get("/job", response_class=HTMLResponse)
    def job(request: Request, key: str):
        j, st = tracker.get_job(key)
        latest = tracker.latest_packet(key)
        packet = latest[1] if latest else None
        return tpl.TemplateResponse(request, "job.html", {
            "key": key, "job": j, "status": st, "match": tracker.get_match(key), "packet": packet,
            "packet_id": latest[0] if latest else None, "hash": latest[3] if latest else "",
            "resume_file": latest[2] if latest else "", "events": tracker.events(key, 50),
            "next": sorted(s.value for s in TRANSITIONS[st] if s not in
                           (Status.APPROVED, Status.SUBMITTED, Status.PENDING_APPROVAL, Status.TAILORED,
                            Status.NOT_PURSUING)),
            "csrf": csrf, "NEEDS_INPUT": NEEDS_INPUT, "droppable": st.value in DROPPABLE,
            "blockers": packet.blockers() if packet else [],
        })

    def back(key):
        return RedirectResponse(f"/job?key={key}", status_code=303)

    @app.post("/approve")
    def approve(key: str = Form(...), content_hash: str = Form(...), token: str = Form(...), note: str = Form("")):
        check(token)
        _, st = tracker.get_job(key)
        if st == Status.TAILORED:
            approval.request(tracker, key)
        try:
            approval.approve(tracker, key, content_hash, note, decided_by="human:dashboard")
        except approval.ApprovalError as e:
            raise HTTPException(409, str(e))
        return back(key)

    @app.post("/reject")
    def reject(key: str = Form(...), token: str = Form(...), note: str = Form("")):
        check(token)
        _, st = tracker.get_job(key)
        if st == Status.TAILORED:
            approval.request(tracker, key)
        approval.reject(tracker, key, note)
        return back(key)

    @app.post("/answer")
    def answer(key: str = Form(...), selector: str = Form(...), value: str = Form(...), token: str = Form(...)):
        check(token)
        from ..submit.forms import set_answer
        try:
            set_answer(tracker, key, selector, value)
        except (KeyError, ValueError) as e:
            raise HTTPException(400, str(e))
        return back(key)

    @app.post("/status")
    def status(key: str = Form(...), new: str = Form(...), token: str = Form(...), note: str = Form("")):
        check(token)
        try:
            if Status(new) == Status.NOT_PURSUING:
                tracker.drop(key, note or "not pursuing")
            else:
                tracker.set_status(key, Status(new), note)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return back(key)

    return app

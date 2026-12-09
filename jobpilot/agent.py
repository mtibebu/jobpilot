"""Autonomous run: Claude drives the pipeline with tools, Perplexity-Computer style.

The agent can discover, score, tailor, prepare forms and QUEUE packets for review. It has no tool that
approves anything. Its submit tool goes through approval.authorize_submission(), which only passes for
a packet you approved (CLI `jobpilot review` or the dashboard), and then still asks you at the terminal.
"""
from __future__ import annotations

import json

from . import approval, llm
from .config import Settings
from .db import Tracker
from .matching import run_matching
from .models import Status
from .profile import load_profile
from .sources import discover
from .tailor import build_packet

SYSTEM = """You are JobPilot, an agent that runs a job search for one candidate.
Goal: surface the best-matching roles, prepare excellent truthful applications, and queue them for the
candidate's approval. You cannot approve anything yourself; submissions only happen for packets the human
approved. Work in this order: discover -> match -> review the shortlist -> tailor the top roles ->
prepare forms -> request approval. Tailor at most {max_tailor} roles per run, highest rank first.
{preferences}Skip roles that look like duplicates or stale reposts.
If a packet has blockers (unsupported claims, fields needing the candidate's input), say what's needed;
don't try to work around them. Finish with a brief report: what's queued for approval and why each fits."""

def preferences_text(settings) -> str:
    """The candidate's preferences from config, in words (empty when none are set)."""
    p = settings.targets.preferences
    parts = []
    if p.preferred_company_types:
        parts.append("roles at " + ", ".join(t.replace("_", " ") for t in p.preferred_company_types))
    if p.preferred_industries:
        parts.append("companies in " + ", ".join(i.replace("_", " ") for i in p.preferred_industries))
    if p.preferred_min_base_usd:
        parts.append(f"base pay of ${p.preferred_min_base_usd:,}+")
    if p.prefer_rsus:
        parts.append("RSUs")
    out = ("Prefer " + "; ".join(parts) + ". ") if parts else ""
    if p.exclude_company_types:
        out += "Never pursue " + ", ".join(t.replace("_", " ") for t in p.exclude_company_types) + " companies. "
    return out


TOOLS = [
    {"name": "discover_jobs", "description": "Pull new postings from all configured ATS boards (and browser "
     "boards if include_browser).", "input_schema": {"type": "object", "properties": {
         "include_browser": {"type": "boolean", "default": False}}}},
    {"name": "match_jobs", "description": "Prefilter and score all newly discovered jobs.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "list_jobs", "description": "List jobs by status with score and rank.",
     "input_schema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": [s.value for s in Status]},
         "limit": {"type": "integer", "default": 20}}, "required": ["status"]}},
    {"name": "get_job", "description": "Full posting and match analysis for one job.",
     "input_schema": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}},
    {"name": "tailor_application", "description": "Generate tailored resume, cover letter and answers, "
     "fact-checked against the profile.", "input_schema": {"type": "object", "properties": {
         "key": {"type": "string"}, "guidance": {"type": "string"}}, "required": ["key"]}},
    {"name": "prepare_form", "description": "Read the employer form and plan every field (Greenhouse/Lever/Ashby).",
     "input_schema": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}},
    {"name": "request_approval", "description": "Queue a packet for the human's review.",
     "input_schema": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}},
    {"name": "submit_application", "description": "Submit a packet the human already approved. Fails otherwise.",
     "input_schema": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}},
]


def run(settings: Settings, tracker: Tracker, max_tailor: int = 5, max_turns: int = 40,
        include_browser: bool = False, log=print) -> str:
    if settings.llm.backend != "api":
        raise llm.LLMError("`jobpilot agent` is a tool-calling loop on the Messages API, so it needs "
                           "llm.backend: api. On the claude_code backend use `jobpilot run`, which does "
                           "the same pipeline without the API.")
    profile = load_profile(settings.profile_path)

    def call(name: str, a: dict):
        if name == "discover_jobs":
            return discover(settings, tracker, include_browser=a.get("include_browser", include_browser),
                            log=lambda *_: None)
        if name == "match_jobs":
            return run_matching(settings, tracker, profile, log=lambda *_: None)
        if name == "list_jobs":
            rows = tracker.list_jobs([Status(a["status"])], limit=a.get("limit", 20))
            return [{k: r[k] for k in ("key", "company", "title", "location", "salary", "score", "rank")}
                    for r in rows]
        if name == "get_job":
            job, st = tracker.get_job(a["key"])
            m = tracker.get_match(a["key"])
            return {"status": st.value, "job": job.model_dump(exclude={"description"}),
                    "description": job.description[:6000], "match": m.model_dump() if m else None}
        if name == "tailor_application":
            pid, packet, _ = build_packet(a["key"], settings, tracker, profile, a.get("guidance", ""))
            return {"packet": pid, "blockers": packet.blockers()}
        if name == "prepare_form":
            from .submit.forms import prepare
            packet = prepare(a["key"], settings, tracker, profile)
            return {"fields": len(packet.field_plan), "blockers": packet.blockers()}
        if name == "request_approval":
            packet = approval.request(tracker, a["key"])
            return {"queued": True, "blockers": packet.blockers()}
        if name == "submit_application":
            from .submit.forms import submit
            return {"submitted": submit(a["key"], settings, tracker)}
        raise ValueError(name)

    messages = [{"role": "user", "content": "Run today's job search and queue the best applications."}]
    system = SYSTEM.format(max_tailor=max_tailor, preferences=preferences_text(settings))
    for _ in range(max_turns):
        resp = llm.client().messages.create(model=settings.models.agent, max_tokens=4000, system=system,
                                            tools=TOOLS, messages=messages)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            return "".join(b.text for b in resp.content if b.type == "text")
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            log(f"  → {b.name} {json.dumps(b.input)[:120]}")
            try:
                out, err = call(b.name, b.input), False
            except Exception as e:                   # surface errors to the agent, e.g. ApprovalError
                out, err = f"{type(e).__name__}: {e}", True
            results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": err,
                            "content": json.dumps(out, default=str)[:20000]})
        messages.append({"role": "user", "content": results})
    return "Stopped after max turns."

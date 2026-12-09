"""Employer application forms (Greenhouse, Lever, Ashby) via Playwright.

prepare():  open the form, read its fields, have Claude draft a value for each one from your profile and
            packet, and store the result as packet.field_plan (part of what you approve).
submit():   only after approval.authorize_submission() passes. Re-reads the live form; if its fields no
            longer match the approved plan, it stops. Fills the form, then either pauses for you to click
            Submit (default) or clicks it itself (approve_then_click). CAPTCHAs always go to you.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from pydantic import BaseModel, Field

from .. import approval, llm
from ..config import Settings
from ..db import Tracker
from ..models import NEEDS_INPUT, Job, Profile, Status, TailoredPacket

SUPPORTED = {"greenhouse", "lever", "ashby"}

SUBMIT_BUTTONS = [
    "button:has-text('Submit application')", "button:has-text('Submit Application')",
    "button#btn-submit", "button[type=submit]", "input[type=submit]",
]
CONFIRM_TEXT = ["thank you for applying", "application has been submitted", "application submitted",
                "we've received your application", "thanks for applying", "application received"]
CAPTCHA_MARKERS = ["g-recaptcha", "hcaptcha", "cf-turnstile", "recaptcha/api"]

# Voluntary self-identification: never inferred, default to declining.
EEO_HINTS = ["gender", "race", "ethnic", "veteran", "disability", "hispanic", "sexual orientation",
             "transgender", "pronoun"]

EXTRACT_JS = r"""
() => {
  const out = [];
  const els = document.querySelectorAll('form input, form textarea, form select, input[type=file]');
  const seen = new Set();
  for (const el of els) {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden','submit','button','image','reset'].includes(type)) continue;
    let sel = el.id ? `#${CSS.escape(el.id)}` : (el.name ? `${el.tagName.toLowerCase()}[name="${el.name}"]` : null);
    if (!sel) continue;
    if (type === 'radio' || type === 'checkbox') {
      sel = el.name ? `input[name="${el.name}"]` : sel;
    }
    if (seen.has(sel)) continue; seen.add(sel);
    let label = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) label = l.innerText; }
    if (!label) label = el.getAttribute('aria-label') || '';
    if (!label) { const l = el.closest('label, fieldset, .field, .application-question, [class*="question"]');
                  if (l) label = (l.querySelector('legend, label, .text, .application-label') || l).innerText; }
    if (!label) label = el.placeholder || el.name || '';
    let options = [];
    if (el.tagName === 'SELECT') options = [...el.options].map(o => o.text.trim()).filter(Boolean);
    if (type === 'radio' || type === 'checkbox') {
      options = [...document.querySelectorAll(sel)].map(r => {
        const l = r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`);
        return (l ? l.innerText : r.value || '').trim(); });
    }
    out.push({ selector: sel, label: label.trim().replace(/\s+/g,' ').slice(0, 300), kind: type,
               required: el.required || /\*\s*$/.test(label.trim()), options });
  }
  return out;
}
"""


class _Plan(BaseModel):
    fields: list[dict] = Field(description="One entry per input field, same order: "
                                           "{selector, label, kind, required, value}")


PLAN_SYSTEM = f"""You fill job application forms for a candidate.
For each field return a value drawn ONLY from <profile>, <packet> or <standard_answers>.
- File inputs: value 'RESUME' for resume/CV, 'COVER_LETTER' for cover letter, '' otherwise.
- Long-form questions (why us, why this role, etc.): adapt from packet.form_answers / cover letter; same facts only.
- select/radio: value must be exactly one of the listed options.
- Voluntary self-identification (gender, race, ethnicity, veteran, disability, orientation): choose the
  'decline / prefer not to say' option if one exists, else ''. Never infer these.
- Work authorization, sponsorship, salary expectations, start date, relocation, clearance, and any legal
  attestation: use the profile/standard_answers if they answer it; otherwise value '{NEEDS_INPUT}'.
- Anything you can't answer truthfully from the inputs and that is required: '{NEEDS_INPUT}'.
- Optional fields you can't answer: ''."""


def _form_url(job: Job) -> str:
    return job.apply_url or job.url


def _launch(pw, settings: Settings, headless: bool | None = None):
    from ..sources.browser_boards import check_profile_lock
    check_profile_lock(settings.browser_profile_dir)          # a second Chrome on the same profile hangs
    return pw.chromium.launch_persistent_context(
        str(settings.browser_profile_dir), headless=settings.submission.headless if headless is None else headless,
        slow_mo=settings.submission.slow_mo_ms, **settings.browser.launch_kwargs())


def read_fields(page, url: str) -> list[dict]:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    for txt in ("Apply for this job", "Apply", "Apply now"):     # some boards hide the form behind a button
        if page.locator("form input").count() >= 3:
            break
        btn = page.get_by_role("button", name=txt)
        if btn.count():
            btn.first.click(); page.wait_for_timeout(1500)
    return page.evaluate(EXTRACT_JS)


def prepare(job_key: str, settings: Settings, tracker: Tracker, profile: Profile) -> TailoredPacket:
    """Read the live form and add a complete field plan to a new packet version (needs approval)."""
    from playwright.sync_api import sync_playwright

    job, status = tracker.get_job(job_key)
    if job.ats not in SUPPORTED:
        raise ValueError(f"{job.ats or job.source} forms aren't automated; apply manually via {job.url}")
    latest = tracker.latest_packet(job_key)
    if not latest:
        raise ValueError("tailor first")
    _, packet, resume_file, _ = latest

    with sync_playwright() as pw:
        ctx = _launch(pw, settings, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        fields = read_fields(page, _form_url(job))
        ctx.close()
    if not fields:
        raise RuntimeError("couldn't find form fields; the form may load in an iframe. Apply manually.")

    user = (f"<profile>{llm.j(profile.model_dump())}</profile>\n"
            f"<standard_answers>{llm.j(profile.standard_answers)}</standard_answers>\n"
            f"<packet>{llm.j({'cover_letter': packet.cover_letter, 'form_answers': packet.form_answers})}</packet>\n"
            f"<job company='{job.company}' title='{job.title}'/>\n<fields>{llm.j(fields)}</fields>")
    plan = llm.structured(settings.models.tailor, PLAN_SYSTEM, user, _Plan, max_tokens=8000).fields
    plan = _sanitize(fields, plan)

    packet.field_plan = plan
    from ..tailor import recheck
    packet = recheck(packet, profile, settings)              # fact-check the new free-text answers too
    data = Path(resume_file).read_bytes()
    pid = tracker.save_packet(job_key, packet, resume_file, packet.content_hash(data))
    if status in (Status.PENDING_APPROVAL, Status.APPROVED):
        tracker.set_status(job_key, Status.TAILORED, "form plan updated; needs fresh approval")
    tracker.log(job_key, "prepared", f"packet {pid}: {len(plan)} fields")
    return packet


def _sanitize(fields: list[dict], plan: list[dict]) -> list[dict]:
    """Trust the extracted selectors/options, not the model's; enforce EEO + option rules."""
    by_sel = {p.get("selector"): p for p in plan}
    out = []
    for f in fields:
        p = by_sel.get(f["selector"], {})
        val = str(p.get("value", "") or "")
        label_l = f["label"].lower()
        if any(h in label_l for h in EEO_HINTS):
            decline = next((o for o in f["options"] if any(w in o.lower() for w in
                            ("decline", "prefer not", "don't wish", "do not wish", "not to answer"))), "")
            val = decline
        elif f["options"] and val not in (NEEDS_INPUT, "") and val not in f["options"]:
            val = NEEDS_INPUT if f["required"] else ""
        if f["required"] and val == "" and f["kind"] != "file":
            val = NEEDS_INPUT
        out.append({**f, "value": val})
    return out


def set_answer(tracker: Tracker, job_key: str, label_or_selector: str, value: str) -> TailoredPacket:
    """Fill a NEEDS_INPUT field (or change any answer) by hand. Creates a new packet version."""
    _, packet, resume_file, _ = tracker.latest_packet(job_key)
    hit = False
    for f in packet.field_plan:
        if label_or_selector in (f["selector"], f["label"]) or label_or_selector.lower() in f["label"].lower():
            if f["options"] and value not in f["options"]:
                raise ValueError(f"'{value}' isn't an option: {f['options']}")
            f["value"] = value; hit = True; break
    if not hit:
        raise KeyError(label_or_selector)
    tracker.save_packet(job_key, packet, resume_file, packet.content_hash(Path(resume_file).read_bytes()))
    _, status = tracker.get_job(job_key)
    if status in (Status.PENDING_APPROVAL, Status.APPROVED):
        tracker.set_status(job_key, Status.TAILORED, "answer edited; needs fresh approval")
    return packet


def _fill(page, plan: list[dict], resume_file: str, cover_file: str) -> None:
    for f in plan:
        v, sel, kind = f["value"], f["selector"], f["kind"]
        if v in ("", None):
            continue
        if v == NEEDS_INPUT:
            raise approval.ApprovalError(f"unanswered field: {f['label']}")
        loc = page.locator(sel)
        if kind == "file":
            path = resume_file if v == "RESUME" else cover_file if v == "COVER_LETTER" else None
            if path:
                loc.first.set_input_files(path)
        elif kind == "select":
            loc.first.select_option(label=v)
        elif kind in ("radio", "checkbox"):
            idx = f["options"].index(v) if v in f["options"] else -1
            if idx >= 0:
                loc.nth(idx).check()
        else:
            loc.first.fill(v)
            if loc.first.get_attribute("role") == "combobox":     # react-select style
                page.keyboard.press("Enter")


def submit(job_key: str, settings: Settings, tracker: Tracker, confirm=input, log=print) -> bool:
    """Returns True if the application was submitted. Every path re-checks the human approval."""
    from playwright.sync_api import sync_playwright

    aid, packet, resume_file = approval.authorize_submission(tracker, job_key)   # raises if not approved
    job, _ = tracker.get_job(job_key)
    from ..liveness import ensure_open
    is_open, why = ensure_open(tracker, job_key)
    if is_open is False:
        raise approval.ApprovalError(f"the posting has closed ({why}); nothing was submitted")
    if not packet.field_plan:
        raise approval.ApprovalError("no form plan; run prepare and re-approve")
    cover_file = str(Path(resume_file).parent / "cover_letter.txt")
    mode = settings.submission.mode

    with sync_playwright() as pw:
        ctx = _launch(pw, settings, headless=False)          # you always see the form being filled
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        live = read_fields(page, _form_url(job))
        if {f["selector"] for f in live} != {f["selector"] for f in packet.field_plan}:
            ctx.close()
            tracker.log(job_key, "submit_aborted", "form changed since approval")
            raise approval.ApprovalError("the form's fields changed since you approved; run prepare again")
        _fill(page, packet.field_plan, resume_file, cover_file)
        shot = Path(resume_file).parent / f"filled-{int(time.time())}.png"
        page.screenshot(path=str(shot), full_page=True)

        captcha = any(m in page.content().lower() for m in CAPTCHA_MARKERS)
        if mode == "fill_and_pause" or captcha:
            why = "CAPTCHA present" if captcha else "fill_and_pause mode"
            log(f"\nForm filled for {job.company} — {job.title} ({why}).\n"
                f"Check the browser window, then click Submit yourself.")
            ans = confirm("Type 'submitted' once you've submitted, or anything else to cancel: ").strip().lower()
            ok = ans == "submitted"
        else:
            final = confirm(f"Last check: submit to {job.company} — {job.title} now? [yes/no] ").strip().lower()
            if final != "yes":
                ok = False
            else:
                btn = next((page.locator(s).first for s in SUBMIT_BUTTONS if page.locator(s).count()), None)
                if btn is None:
                    raise RuntimeError("submit button not found; submit manually in the open window")
                btn.click()
                page.wait_for_timeout(5000)
                body = page.inner_text("body").lower()
                ok = any(t in body for t in CONFIRM_TEXT)
                page.screenshot(path=str(Path(resume_file).parent / f"confirmation-{int(time.time())}.png"),
                                full_page=True)
                if not ok:
                    log("Didn't see a confirmation message. Check the window; any validation errors are shown there.")
                    ok = confirm("Did it submit? [yes/no] ").strip().lower() == "yes"
        ctx.close()

    if ok:
        tracker.consume_approval(aid)
        tracker.set_status(job_key, Status.SUBMITTED, f"approval {aid}; mode {mode}; screenshot {shot.name}")
    else:
        tracker.log(job_key, "submit_cancelled", "")
    return ok


def plan_summary(packet: TailoredPacket) -> str:
    return json.dumps([{k: f[k] for k in ("label", "value", "required")} for f in packet.field_plan], indent=1)

from __future__ import annotations

import csv
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import typer

from . import approval
from .config import load_settings
from .db import Tracker
from .models import DROPPABLE, Status

app = typer.Typer(add_completion=False, help="JobPilot: skill-matched job search with a human approval gate.")


def _cfg() -> Path:
    from .workspace import config_path
    return config_path()


def _ctx():
    cfg = _cfg()
    if not cfg.exists():
        typer.secho(f"No JobPilot workspace at {cfg.parent}. Run: jobpilot init   (or set JOBPILOT_HOME)", fg="red")
        raise typer.Exit(1)
    os.chdir(cfg.parent)                     # relative paths in config.yaml (./data) are relative to it
    s = load_settings(cfg)
    return s, Tracker(s.db_path)


def _profile(s):
    from .profile import load_profile
    if not s.profile_path.exists():
        typer.secho("No profile yet. Run: jobpilot profile-import <resume.pdf>, or have your AI assistant write "
                    "data/profile.yaml (see: jobpilot profile-schema)", fg="red"); raise typer.Exit(1)
    return load_profile(s.profile_path)


@app.command()
def init(path: Path = typer.Argument(None, help="Workspace folder (default: $JOBPILOT_HOME, else ~/jobpilot)")):
    """Create your workspace: config.yaml and data/. Your files live here, apart from JobPilot's code."""
    from .workspace import init as ws_init
    cfg, created = ws_init(path)
    if not created:
        typer.echo(f"Workspace already set up: {cfg}"); return
    typer.echo(f"Created {cfg} and {cfg.parent / 'data'}")
    if path and Path(path).expanduser().resolve() != (Path.home() / "jobpilot").resolve():
        typer.secho(f"Point JobPilot at it from anywhere with: export JOBPILOT_HOME={cfg.parent}", fg="cyan")
    typer.echo("Next: jobpilot setup --role ... --area ...   and   jobpilot profile-import <resume>")


@app.command()
def where():
    """Show which workspace (config.yaml and data/) JobPilot is using."""
    cfg = _cfg()
    typer.echo(f"config: {cfg}{'' if cfg.exists() else '  (not created yet: jobpilot init)'}")
    typer.echo(f"data:   {cfg.parent / 'data'}")


COMPANY_TYPES = ["ai_lab", "ai_startup", "big_tech", "enterprise", "consulting", "academia", "government", "other"]
INDUSTRIES = ["finance", "healthcare", "high_tech", "public_sector", "education", "other"]
CLEARANCES = ["none", "public_trust", "secret", "top_secret", "ts_sci"]


@app.command()
def setup(
    role: list[str] = typer.Option(None, help="Target role title; repeat for several (replaces the list)"),
    add_role: list[str] = typer.Option(None, help="Add a role, keeping the others"),
    area: list[str] = typer.Option(None, help="Where you can work on-site/hybrid, e.g. 'Austin, TX'; repeat "
                                              "(replaces the list)"),
    remote: bool = typer.Option(None, "--remote/--no-remote", help="Fully remote anywhere in the US is OK"),
    home_state: list[str] = typer.Option(None, help="Remote limited to this state is OK too (default: the "
                                                    "states of your areas)"),
    min_base: int = typer.Option(None, help="Preferred minimum base pay in USD (raises rank; 0 = none)"),
    rsus: bool = typer.Option(None, "--rsus/--no-rsus", help="Prefer roles with RSUs"),
    prefer_type: list[str] = typer.Option(None, help=f"Preferred company type: {', '.join(COMPANY_TYPES)}"),
    avoid_type: list[str] = typer.Option(None, help="Company type to exclude entirely, e.g. consulting"),
    industry: list[str] = typer.Option(None, help=f"Preferred industry: {', '.join(INDUSTRIES)}"),
    exclude_company: list[str] = typer.Option(None, help="A company to never show (exact name); repeat"),
    exclude_keyword: list[str] = typer.Option(None, help="Skip postings containing this; repeat"),
    clearance: str = typer.Option(None, help=f"Security clearance you hold: {', '.join(CLEARANCES)}"),
    backend: str = typer.Option(None, help="Model calls: api (ANTHROPIC_API_KEY) or claude_code (your Claude "
                                           "subscription via the Claude Code CLI)"),
    company: list[str] = typer.Option(None, help="Follow a company's job board: 'Name:greenhouse|lever|ashby:slug' "
                                                 "(find it with jobpilot find-board)"),
    board: list[str] = typer.Option(None, help="Add a job-site search: 'name=URL' (any site; see README)"),
    lab_dir: str = typer.Option(None, help="Your technical-learning-lab clone, for interview prep kits"),
    allow_model_calls: bool = typer.Option(None, "--allow-model-calls/--no-model-calls",
                                           help="The user agrees that model calls may send their resume/profile "
                                                "and job postings to the model backend (ask them first)"),
):
    """Set your search from plain answers: roles, where you can work, pay, company preferences. Built for AI
    assistants to call from a conversation; only the options you pass change. Prints the result."""
    from .workspace import set_values, summary
    cfg = _cfg()
    if not cfg.exists():
        from .workspace import init as ws_init
        ws_init(cfg.parent)
    for v, allowed, what in ((prefer_type, COMPANY_TYPES, "company type"), (avoid_type, COMPANY_TYPES, "company type"),
                             (industry, INDUSTRIES, "industry"),
                             ([clearance] if clearance else None, CLEARANCES, "clearance")):
        bad = [x for x in (v or []) if x not in allowed]
        if bad:
            raise typer.BadParameter(f"unknown {what}: {', '.join(bad)} (choose from {', '.join(allowed)})")
    if backend and backend not in ("api", "claude_code"):
        raise typer.BadParameter("backend is api or claude_code")
    ch: dict = {}
    add: dict = {}
    if role:
        ch["targets.roles"] = list(role)
    if add_role:
        add["targets.roles"] = list(add_role)
    if area is not None and area:
        ch["targets.location.onsite_areas"] = list(area)
        ch["targets.location.enforce"] = True
    if remote is not None:
        ch["targets.location.allow_us_remote"] = remote
    if home_state:
        ch["targets.location.home_states"] = list(home_state)
    if min_base is not None:
        ch["targets.preferences.preferred_min_base_usd"] = min_base
    if rsus is not None:
        ch["targets.preferences.prefer_rsus"] = rsus
    if prefer_type:
        ch["targets.preferences.preferred_company_types"] = list(prefer_type)
    if avoid_type:
        ch["targets.preferences.exclude_company_types"] = list(avoid_type)
    if industry:
        ch["targets.preferences.preferred_industries"] = list(industry)
    if exclude_company:
        add["targets.exclude_companies"] = list(exclude_company)
    if exclude_keyword:
        add["targets.exclude_keywords"] = list(exclude_keyword)
    if clearance:
        ch["targets.clearance.held"] = clearance
    if backend:
        ch["llm.backend"] = backend
    if lab_dir:
        ch["interview.lab_dir"] = str(Path(lab_dir).expanduser())
    if allow_model_calls is not None:
        ch["llm.data_consent"] = allow_model_calls
    if company:
        items = []
        for c in company:
            parts = c.split(":")
            if len(parts) != 3 or parts[1] not in ("greenhouse", "lever", "ashby"):
                raise typer.BadParameter(f"--company '{c}': use Name:greenhouse|lever|ashby:slug")
            items.append({"name": parts[0], "ats": parts[1], "slug": parts[2]})
        add["companies"] = items
    if board:
        for b in board:
            name, _, url = b.partition("=")
            if not name or not url.startswith("http"):
                raise typer.BadParameter(f"--board '{b}': use name=https://...")
            add.setdefault(f"browser_boards.{name.strip()}", []).append(url.strip())
    if ch or add:
        try:
            set_values(cfg, ch, add)
        except ValueError as e:
            typer.secho(f"Not saved: {e}", fg="red"); raise typer.Exit(1)
    s, _ = _ctx()
    typer.secho(f"Your search ({cfg}):", bold=True)
    for line in summary(s):
        typer.echo(f"  {line}")
    if not s.profile_path.exists():
        typer.secho("No profile yet: jobpilot profile-import <resume>  (or have your assistant write data/profile.yaml)",
                    fg="yellow")


config_app = typer.Typer(help="Read or change config.yaml (comments are kept; changes are validated first).")
app.add_typer(config_app, name="config")


@config_app.command("show")
def config_show():
    """Your search settings in plain words."""
    from .workspace import summary
    s, _ = _ctx()
    for line in summary(s):
        typer.echo(line)


@config_app.command("get")
def config_get(key: str = typer.Argument(..., help="Dotted path, e.g. targets.location.onsite_areas")):
    import json
    from .workspace import get_value
    try:
        typer.echo(json.dumps(get_value(_cfg(), key), default=str, indent=2))
    except KeyError:
        typer.secho(f"{key} isn't set in config.yaml (the default applies)", fg="yellow"); raise typer.Exit(1)


@config_app.command("set")
def config_set(key: str = typer.Argument(..., help="Dotted path, e.g. targets.preferences.preferred_min_base_usd"),
               value: str = typer.Argument(..., help="A YAML value: 180000, true, '[\"Austin, TX\"]', text")):
    """Set any config value. Rejected, with nothing written, if the result isn't a valid config."""
    from .workspace import parse_value, set_values
    try:
        set_values(_cfg(), {key: parse_value(value)})
    except ValueError as e:
        typer.secho(f"Not saved: {e}", fg="red"); raise typer.Exit(1)
    typer.echo(f"{key} = {parse_value(value)!r}")


@app.command("profile-schema")
def profile_schema():
    """The fields of data/profile.yaml, for an AI assistant writing it from your resume."""
    import json
    from .models import Profile
    typer.echo(json.dumps(Profile.model_json_schema(), indent=2))


@app.command("profile-validate")
def profile_validate():
    """Check data/profile.yaml loads, and say what's still missing."""
    s, _ = _ctx()
    p = _profile(s)
    typer.echo(f"OK: {p.name}, {len(p.skills)} skills, {len(p.experience)} roles, {len(p.projects)} projects")
    missing = [f for f, v in (("email", p.email), ("phone", p.phone), ("location", p.location),
                              ("work_authorization", p.work_authorization)) if not v]
    if p.needs_sponsorship is None:
        missing.append("needs_sponsorship")
    if missing:
        typer.secho("Still to fill in (forms need them): " + ", ".join(missing), fg="yellow")


@app.command("profile-import")
def profile_import(resumes: list[Path],
                   yes: bool = typer.Option(False, "--yes", "-y",
                                            help="The user has agreed to send the resume text to the model backend")):
    """Parse one or more resume variants into data/profile.yaml (review and edit it afterwards).

    Sends the full resume text to the configured model backend; asks first unless --yes."""
    from . import llm
    from .profile import import_resume
    s, _ = _ctx()
    names = ", ".join(r.name for r in resumes)
    typer.secho(f"profile-import sends the full text of {names} (name, contact details, employment and education "
                f"history) to {llm.destination()}.", fg="yellow")
    if not yes:
        if not sys.stdin.isatty():
            typer.echo("Nothing sent. Re-run with --yes once the user has agreed, or write data/profile.yaml "
                       "yourself (jobpilot profile-schema) so the resume isn't sent anywhere by JobPilot.")
            raise typer.Exit(2)
        if not typer.confirm("Send it?", default=False):
            typer.echo("Nothing sent.")
            raise typer.Exit(1)
    dests = []
    for r in resumes:
        dest = s.data_dir / "resumes" / r.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if r.resolve() != dest.resolve():
            shutil.copy(r, dest)
        dests.append(dest)
    with llm.allowed_once():
        p = import_resume(dests, s.profile_path, s.models.tailor)
    typer.echo(f"Profile for {p.name}: {len(p.skills)} skills, {len(p.experience)} roles -> {s.profile_path}")
    typer.secho("Now open it and fill in work_authorization, needs_sponsorship and standard_answers.", fg="yellow")


@app.command()
def discover(browser: bool = typer.Option(False, help="Also read HiringCafe/Lenny's/LinkedIn/Indeed in your browser"),
             max_jobs: int = 25):
    """Pull new postings from all sources."""
    from .sources import discover as run
    s, t = _ctx()
    counts = run(s, t, include_browser=browser, browser_max_jobs=max_jobs)
    typer.echo(f"New jobs: {sum(counts.values())}")


@app.command("add-url")
def add_url(url: str):
    """Import one posting you found anywhere (ATS links are fetched via API, others via your browser)."""
    from .sources.browser_boards import import_url
    s, t = _ctx()
    job = import_url(url, s, headless=s.submission.headless)
    if not job:
        typer.secho("Couldn't read that posting.", fg="red"); raise typer.Exit(1)
    t.upsert_job(job)
    typer.echo(f"Added {job.key}: {job.company} — {job.title}")


@app.command("import-page")
def import_page_cmd(files: list[Path] = typer.Argument(None, help="Saved .html pages"),
                    latest: bool = typer.Option(False, help="Use the newest .html saved in ~/Downloads today"),
                    board: str = typer.Option(None, help="hiringcafe, lennysjobs, ... (labels the source)")):
    """Import jobs from results pages you saved in your normal browser (for sites that block automation)."""
    from .sources.browser_boards import import_page, latest_saved_page
    s, t = _ctx()
    files = list(files or [])
    if latest:
        f = latest_saved_page()
        if not f:
            typer.secho("No .html saved in ~/Downloads in the last 24 hours.", fg="red"); raise typer.Exit(1)
        typer.echo(f"Using {f}")
        files.append(f)
    if not files:
        typer.secho("Give one or more saved pages, or --latest.", fg="red"); raise typer.Exit(1)
    total = new = 0
    for f in files:
        jobs = import_page(f, board, s)
        total += len(jobs)
        new += sum(t.upsert_job(j) for j in jobs)
    typer.echo(f"{total} jobs read, {new} new. Next: jobpilot match")


@app.command("check-open")
def check_open(all_jobs: bool = typer.Option(False, "--all", help="Also check unscored jobs (many requests)")):
    """Check whether shortlisted and in-progress postings are still open; mark closed ones."""
    from .liveness import ACTIVE, IN_PLAY, check_tracked
    s, t = _ctx()
    c = check_tracked(t, ACTIVE if all_jobs else IN_PLAY)
    typer.echo(f"{c['open']} open, {c['closed']} closed (marked), {c['unknown']} couldn't be checked.")


@app.command("browser-login")
def browser_login_cmd(sites: list[str] = typer.Argument(None)):
    """Sign in to LinkedIn / Indeed / others once in JobPilot's own browser profile."""
    from .sources.browser_boards import browser_login
    s, _ = _ctx()
    browser_login(s, sites or ["https://www.linkedin.com/login", "https://secure.indeed.com/auth"])
    typer.echo("Saved. Later runs reuse these sign-ins.")


@app.command("debug-board")
def debug_board_cmd(board: str, url: str = typer.Argument(None)):
    """Show exactly what the reader sees on a board page, and save it to data/debug/."""
    from .sources.browser_boards import debug_board, ensure_board
    s, _ = _ctx()
    url = url or (s.browser_boards.get(board) or [None])[0]
    if not url:
        typer.secho("Give a search URL, or add one under browser_boards in config.yaml", fg="red"); raise typer.Exit(1)
    ensure_board(board, [url])
    debug_board(board, url, s)


@app.command()
def match(limit: int = 1000):
    """Prefilter and Claude-score discovered jobs; shortlist the strong ones. Safe to rerun: it continues
    with whatever is still unscored."""
    from .matching import run_matching
    from .runlock import AlreadyRunning, run_lock
    s, t = _ctx()
    try:
        with run_lock(s.data_dir):
            c = run_matching(s, t, _profile(s), limit=limit)
    except AlreadyRunning as e:
        typer.secho(f"{e}. Try again when it finishes.", fg="yellow"); raise typer.Exit(1)
    typer.echo(match_summary(c) + ".")
    if c.get("stopped_for_limit"):
        raise typer.Exit(75)      # EX_TEMPFAIL: try again later


@app.command("list")
def list_(status: list[Status] = typer.Option(None), limit: int = 30):
    """List jobs (default: shortlist and in-flight)."""
    s, t = _ctx()
    statuses = status or [Status.SHORTLISTED, Status.TAILORED, Status.PENDING_APPROVAL, Status.APPROVED,
                          Status.SUBMITTED, Status.INTERVIEWING, Status.OFFER]
    for r in t.list_jobs(statuses, limit):
        rank = f"{r['rank']:5.1f}" if r["rank"] is not None else "    -"
        typer.echo(f"{rank}  {r['status']:<16} {r['company'][:22]:<22} {r['title'][:48]:<48} {r['key']}")


@app.command()
def show(key: str):
    """Posting, match analysis and history for one job."""
    s, t = _ctx()
    job, st = t.get_job(key)
    m = t.get_match(key)
    typer.secho(f"{job.company} — {job.title}  [{st.value}]", bold=True)
    typer.echo(f"{job.location} | {job.salary or 'pay not posted'} | {job.url}")
    if m:
        typer.echo(f"\nScore {m.score}  rank {m.final_rank}  ({'; '.join(m.preference_notes)})")
        typer.echo(f"Type {m.company_type}, industry {m.industry}, equity {m.equity}")
        if m.location_fit != "unknown":
            typer.echo(f"Location: {m.location_fit}" + (f" ({m.location_note})" if m.location_note else ""))
        if m.clearance not in ("unknown", "none"):
            typer.echo(f"Clearance: {m.clearance}" + (f" ({m.clearance_level})" if m.clearance_level else ""))
        typer.echo(f"Matched: {', '.join(m.matched_skills)}\nGaps: {', '.join(m.missing_skills)}\n{m.rationale}")
        if m.red_flags:
            typer.secho("Red flags: " + "; ".join(m.red_flags), fg="yellow")
    typer.echo("\nHistory:")
    for e in reversed(t.events(key, 30)):
        typer.echo(f"  {e['created_at']}  {e['kind']}  {e['detail'] or ''}")


@app.command()
def locations(all_jobs: bool = typer.Option(False, "--all", help="Also list every unscored job's verdict")):
    """Preview the location rules on your tracked jobs (changes nothing). `match` applies them."""
    from collections import Counter
    from .location import location_verdict
    s, t = _ctx()
    pol = s.targets.location
    typer.echo(f"On-site/hybrid OK in: {', '.join(pol.onsite_areas)}")
    typer.echo(f"US remote: {'yes' if pol.allow_us_remote else 'no'}   enforce: {pol.enforce}\n")

    def verdict(row):
        job, _ = t.get_job(row["key"])
        return location_verdict(job.location, job.remote, pol.onsite_areas, pol.allow_us_remote, job.description,
                                pol.home_states)

    active = t.list_jobs([Status.SHORTLISTED, Status.TAILORED, Status.PENDING_APPROVAL, Status.APPROVED], 100000)
    if active:
        typer.secho("In progress / shortlisted:", bold=True)
        mark = {"ok": ("keep", "green"), "no": ("drop", "red"), "unclear": ("Claude decides", "yellow")}
        for r in active:
            v, why = verdict(r)
            label, color = mark[v]
            typer.secho(f"  {label:<14}", fg=color, nl=False)
            typer.echo(f" {r['status']:<16} {r['company'][:18]:<18} {r['title'][:40]:<40} {why}")
    pending = t.list_jobs([Status.DISCOVERED], 100000)
    if pending:
        c = Counter(verdict(r)[0] for r in pending)
        typer.secho(f"\nUnscored ({len(pending)}): {c['ok']} in your area, {c['unclear']} for Claude to check, "
                    f"{c['no']} dropped before any Claude call", bold=True)
        if all_jobs:
            for r in pending:
                v, why = verdict(r)
                typer.echo(f"  {v:<8} {r['company'][:18]:<18} {r['title'][:40]:<40} {why}")


@app.command()
def tailor(key: str, guidance: str = ""):
    """Generate a tailored, fact-checked resume + cover letter."""
    from .tailor import build_packet
    s, t = _ctx()
    pid, packet, f = build_packet(key, s, t, _profile(s), guidance)
    typer.echo(f"Packet {pid} -> {f.parent}  (evidence_map.md is next to the resume)")
    _print_review_aids(packet)
    _print_blockers(packet)
    typer.echo(f"Interview prep for this resume: jobpilot prep '{key}'")


@app.command()
def prepare(key: str):
    """Read the employer's form and plan every field (adds to the packet you'll approve)."""
    from .submit.forms import prepare as run
    s, t = _ctx()
    packet = run(key, s, t, _profile(s))
    typer.echo(f"{len(packet.field_plan)} fields planned.")
    _print_blockers(packet)


@app.command()
def answer(key: str, field: str, value: str):
    """Answer a form field marked as needing your input (match by label text)."""
    from .submit.forms import set_answer
    s, t = _ctx()
    p = set_answer(t, key, field, value)
    _print_blockers(p)


@app.command()
def review(key: str = typer.Argument(None)):
    """Review queued packets and approve, reject or edit them. This is the only way to approve."""
    s, t = _ctx()
    keys = [key] if key else [r["key"] for r in t.list_jobs([Status.TAILORED, Status.PENDING_APPROVAL])]
    if not keys:
        typer.echo("Nothing to review."); return
    for k in keys:
        job, st = t.get_job(k)
        if st == Status.TAILORED:
            approval.request(t, k)
        pid, packet, resume_file, h = t.latest_packet(k)
        typer.secho(f"\n{'=' * 80}\n{job.company} — {job.title}\n{job.url}\n{'=' * 80}", bold=True)
        typer.echo(packet.resume_markdown)
        typer.secho("\n--- Cover letter ---", bold=True); typer.echo(packet.cover_letter)
        if packet.field_plan:
            typer.secho("\n--- Form answers ---", bold=True)
            for f in packet.field_plan:
                if f["value"]:
                    typer.echo(f"  {f['label'][:70]}: {f['value'][:300]}")
        else:
            typer.secho("\n(No form plan yet: run `prepare` before approving if you want jobpilot to fill the form.)",
                        fg="yellow")
        _print_review_aids(packet)
        typer.echo(f"\nFiles: {Path(resume_file).parent}\nContent hash: {h[:16]}")
        if packet.blockers():
            _print_blockers(packet)
            typer.echo("Fix with `answer`, `edit`, or re-`tailor`; skipping approval.")
            continue
        choice = typer.prompt("[a]pprove / [r]eject / [e]dit / [s]kip", default="s").lower()
        if choice.startswith("a"):
            aid = approval.approve(t, k, h, note=typer.prompt("Note", default=""))
            typer.secho(f"Approved (#{aid}). Submit with: jobpilot submit '{k}'", fg="green")
        elif choice.startswith("r"):
            approval.reject(t, k, typer.prompt("Reason", default=""))
        elif choice.startswith("e"):
            edit(k)


@app.command()
def edit(key: str):
    """Edit the resume / cover letter in $EDITOR; creates a new packet version and re-runs the fact check."""
    from .tailor import recheck, render_docx
    s, t = _ctx()
    pid, packet, resume_file, _ = t.latest_packet(key)
    sep = "\n\n=====COVER LETTER BELOW (keep this line)=====\n\n"
    with tempfile.NamedTemporaryFile("w+", suffix=".md", delete=False) as fh:
        fh.write(packet.resume_markdown + sep + packet.cover_letter); path = fh.name
    subprocess.call([os.environ.get("EDITOR", "nano"), path])
    resume_md, _, cover = Path(path).read_text().partition(sep.strip())
    packet.resume_markdown, packet.cover_letter = resume_md.strip(), cover.strip()
    packet = recheck(packet, _profile(s), s, t.get_job(key)[0])
    f = render_docx(packet.resume_markdown, Path(resume_file))
    (f.parent / "resume.md").write_text(packet.resume_markdown)
    (f.parent / "cover_letter.txt").write_text(packet.cover_letter)
    t.save_packet(key, packet, str(f), packet.content_hash(f.read_bytes()))
    _, st = t.get_job(key)
    if st in (Status.PENDING_APPROVAL, Status.APPROVED, Status.REJECTED_BY_ME):
        t.set_status(key, Status.TAILORED, "edited; needs fresh approval")
    _print_blockers(packet)


@app.command()
def submit(key: str):
    """Fill and submit an APPROVED application (refuses anything else)."""
    from .submit.forms import submit as run
    s, t = _ctx()
    try:
        ok = run(key, s, t)
    except approval.ApprovalError as e:
        typer.secho(f"Blocked: {e}", fg="red"); raise typer.Exit(1)
    typer.echo("Submitted and tracked." if ok else "Not submitted.")


@app.command()
def status(key: str, new: Status, note: str = ""):
    """Record what happened next: interviewing, offer, declined, withdrawn, not_pursuing, archived."""
    s, t = _ctx()
    if new == Status.NOT_PURSUING:
        t.drop(key, note or "not pursuing")
    else:
        t.set_status(key, new, note)
    typer.echo(f"{key} -> {new.value}")


@app.command()
def followed(mute: str = typer.Option("", help="Stop reading a board: its slug, e.g. betterup"),
             unmute: str = typer.Option("", help="Start reading it again")):
    """Company boards JobPilot follows beyond your companies list (because a relevant job turned up there)."""
    from .discovery import followed_path, load_followed, save_followed
    s, _ = _ctx()
    boards = load_followed(s)
    for slug, flag in ((mute, True), (unmute, False)):
        if slug:
            hit = [b for b in boards if b["slug"].lower() == slug.lower()]
            if not hit:
                raise typer.BadParameter(f"not following '{slug}'")
            for b in hit:
                b["muted"] = flag
            save_followed(s, boards)
    if not boards:
        typer.echo("Not following any boards beyond your companies list yet. They're added when a job site "
                   "(LinkedIn, Built In, TrueUp...) leads to a relevant role on a Greenhouse, Lever or Ashby board.")
        return
    for b in boards:
        typer.echo(f"  {'(muted) ' if b.get('muted') else ''}{b['name']:<24} {b['ats']}/{b['slug']:<22} "
                   f"via {b.get('found_via', '')}")
    typer.echo(f"\n{len(boards)} boards in {followed_path(s)}. Move one into companies in config.yaml to keep it "
               f"for good, or --mute it.")


@app.command("find-board")
def find_board_cmd(company: str, slug: str = typer.Option("", help="Slug to try first")):
    """Find a company's public Greenhouse / Lever / Ashby board, for the companies list in config.yaml."""
    from .sources.ats import find_board
    hits = find_board(company, slug)
    if not hits:
        typer.echo(f"No public Greenhouse, Lever or Ashby board found for {company}. Open its careers page: the "
                   f"Apply links show which ATS it uses (or it may use Workday and the like, which JobPilot "
                   f"reads only via add-url).")
        raise typer.Exit(1)
    for ats, sl, n in hits:
        typer.echo(f"  - {{name: {company}, ats: {ats}, slug: {sl}}}    # {n} open")


@app.command()
def drop(key: str, reason: str = typer.Option("", "--reason", "-r", help="Why, e.g. 'needs deep networking'")):
    """Stop pursuing a job before applying (gaps, red flags...). It leaves the shortlist for good, any approval
    is revoked, and reposts of the same role are screened out automatically. Undo with `restore`."""
    s, t = _ctx()
    job, st = t.get_job(key)
    if st.value not in DROPPABLE:
        raise typer.BadParameter(f"it's {st.value}; after applying, use `jobpilot status '{key}' withdrawn`")
    if not reason:                                # default: the match's own red flags and gaps
        m = t.get_match(key)
        parts = (m.red_flags[:2] + ([f"gaps: {', '.join(m.missing_skills[:3])}"] if m.missing_skills else [])) if m else []
        reason = "; ".join(parts)
    t.drop(key, reason or "not pursuing")
    typer.echo(f"Dropped {job.company} — {job.title}" + (f" ({reason})" if reason else ""))


@app.command()
def restore(key: str):
    """Put a job you dropped back on the shortlist."""
    s, t = _ctx()
    t.set_status(key, Status.SHORTLISTED, "restored")
    typer.echo(f"{key} -> shortlisted")


@app.command()
def stats():
    """Pipeline counts."""
    s, t = _ctx()
    for k, v in sorted(t.stats().items(), key=lambda kv: -kv[1]):
        typer.echo(f"{v:6}  {k}")


@app.command()
def export(out: Path = Path("applications.csv")):
    """Export the tracker to CSV."""
    s, t = _ctx()
    rows = t.list_jobs(None, 100000)
    cols = ["company", "title", "status", "score", "rank", "location", "salary", "url", "source", "discovered_at",
            "updated_at", "key"]
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    typer.echo(f"{len(rows)} rows -> {out}")


@app.command()
def agent(max_tailor: int = 5, browser: bool = False):
    """Let Claude drive discover -> match -> tailor -> prepare -> queue (needs llm.backend: api)."""
    from .agent import run
    from .llm import LLMError
    s, t = _ctx()
    try:
        typer.echo(run(s, t, max_tailor=max_tailor, include_browser=browser))
    except LLMError as e:
        typer.secho(str(e), fg="red"); raise typer.Exit(1)
    typer.secho("\nReview the queue with `jobpilot review` or `jobpilot dashboard`.", fg="cyan")


@app.command("run")
def run_pipeline(max_tailor: int = 5, browser: bool = False, skip_discover: bool = False):
    """Fixed pipeline on either backend: discover -> match -> tailor top N -> prepare -> queue."""
    from .pipeline import run
    from .runlock import AlreadyRunning, run_lock
    s, t = _ctx()
    try:
        with run_lock(s.data_dir):
            r = run(s, t, max_tailor=max_tailor, include_browser=browser, skip_discover=skip_discover)
    except AlreadyRunning as e:
        typer.secho(f"{e}. Try again when it finishes.", fg="yellow"); raise typer.Exit(1)
    typer.secho(f"\nReady for your approval: {len(r['queued'])}", fg="green")
    for q in r["queued"]:
        typer.echo(f"  {q['job']}")
    if r["needs_you"]:
        typer.secho(f"Need your input first: {len(r['needs_you'])}", fg="yellow")
        for q in r["needs_you"]:
            typer.echo(f"  {q['job']}: " + "; ".join(q["blockers"][:3]))
    if r.get("closed"):
        typer.echo("Skipped, posting closed: " + ", ".join(r["closed"]))
    if r["manual_apply"]:
        typer.echo("Documents ready, apply manually: " + ", ".join(r["manual_apply"]))
    for e in r["errors"]:
        typer.secho(f"  ! {e['job']}: {e['error']}", fg="red")
    typer.secho("\nReview with `jobpilot review` or `jobpilot dashboard`.", fg="cyan")


@app.command()
def doctor(live: bool = typer.Option(False, help="Also make one tiny model call through the backend")):
    """Check that the configured LLM backend is set up."""
    from pydantic import BaseModel
    from . import llm
    s, _ = _ctx()
    typer.echo(f"Backend: {s.llm.backend}")
    typer.echo(f"Model calls send their text (your profile, resume, job postings) to {llm.destination()}.")
    ok_all = True
    for name, ok, detail in llm.doctor():
        ok_all &= ok
        typer.secho(f"  {'✓' if ok else '✗'} {name}" + (f": {detail}" if detail else ""),
                    fg="green" if ok else "red")
    if live and ok_all:
        class Ping(BaseModel):
            ok: bool
            word: str
        try:
            r = llm.structured(s.models.screen, "Reply with the requested object.",
                               "Return ok=true and word='ready'.", Ping, max_tokens=100)
            typer.secho(f"  ✓ live call via {s.models.screen}: {r.word}", fg="green")
        except Exception as e:
            typer.secho(f"  ✗ live call failed: {e}", fg="red"); ok_all = False
    if not ok_all:
        raise typer.Exit(1)


@app.command()
def dashboard(port: int = 8765):
    """Local web dashboard for the pipeline and approvals (binds to 127.0.0.1 only)."""
    import uvicorn
    from .web.app import create_app
    s, t = _ctx()
    uvicorn.run(create_app(s, t), host="127.0.0.1", port=port)


@app.command("scheduled-run", hidden=True)
def scheduled_run(discover_first: bool = typer.Option(False, "--discover", help="Run discover (ATS boards) first")):
    """What the schedule runs: [discover] + match everything unscored, with a dated log and a notification."""
    from .matching import run_matching
    from .runlock import AlreadyRunning, run_lock
    from .schedule import notify, run_log_path
    from .sources import discover as run_discover
    s, t = _ctx()
    log_path = run_log_path(s.data_dir / "logs")
    fh = log_path.open("a")

    def log(msg=""):
        line = str(msg)
        print(line, flush=True)
        fh.write(line + "\n"); fh.flush()

    from datetime import datetime
    log(f"JobPilot scheduled run {datetime.now():%Y-%m-%d %H:%M} (backend: {s.llm.backend})")
    code = 0
    try:
        with run_lock(s.data_dir):
            if discover_first:
                log("Discovering (job boards with APIs only; browser boards need you there)...")
                new = run_discover(s, t, include_browser=False, log=log)
                log(f"  {sum(new.values())} new jobs")
            from .liveness import check_tracked
            log("Checking that shortlisted and in-progress postings are still open...")
            oc = check_tracked(t, log=log)
            if oc["closed"]:
                log(f"  {oc['closed']} closed since last time")
            c = run_matching(s, t, _profile(s), limit=100000, log=log)
            summary = match_summary(c) + (" (stopped at usage limit)" if c.get("stopped_for_limit") else "")
            log(summary)
            if c["scored"] or c.get("stopped_for_limit"):
                notify("JobPilot", summary)
            code = 75 if c.get("stopped_for_limit") else 0
    except AlreadyRunning as e:
        log(f"Skipped: {e}.")
    except Exception as e:
        log(f"Failed: {type(e).__name__}: {e}")
        notify("JobPilot scheduled run failed", str(e)[:180])
        code = 1
    finally:
        fh.close()
    raise typer.Exit(code)


schedule_app = typer.Typer(help="Run match automatically on your Mac (launchd).")
app.add_typer(schedule_app, name="schedule")


@schedule_app.command("install")
def schedule_install(at: list[str] = typer.Option(["07:30"], help="Time(s) to run, 24h; repeat for more"),
                     discover_first: bool = typer.Option(False, "--discover",
                                                         help="Also pull new jobs from the ATS boards first")):
    """Install (or replace) the scheduled run."""
    from . import schedule as sch
    s, _ = _ctx()
    try:
        p = sch.install(Path.cwd().resolve(), _cfg().resolve(), at, discover_first, s.llm.claude_path,
                        (s.data_dir / "logs").resolve())
    except (RuntimeError, ValueError) as e:
        typer.secho(str(e), fg="red"); raise typer.Exit(1)
    times = ", ".join(f"{h:02d}:{m:02d}" for h, m in sch.parse_times(at))
    typer.secho(f"Scheduled daily at {times}" + (" (discover + match)" if discover_first else " (match)"), fg="green")
    typer.echo(f"Job file: {p}\nLogs: {(s.data_dir / 'logs').resolve()}\n"
               "Test it now in the scheduler's environment: jobpilot schedule run-now")


@schedule_app.command("status")
def schedule_status():
    """Show whether the schedule is installed, its times, and the latest run log."""
    from . import schedule as sch
    s, _ = _ctx()
    st = sch.status()
    if not st["installed"]:
        typer.echo("Not installed. Add it with: jobpilot schedule install --at 07:30"); return
    typer.echo(f"Installed: daily at {', '.join(st['times'])}" + (" (discover + match)" if st["discover"] else "")
               + ("" if st["loaded"] else "  [not loaded: run schedule install again]"))
    logs = sorted((s.data_dir / "logs").glob("run-*.log"))
    if logs:
        typer.echo(f"\nLatest run ({logs[-1].name}):")
        for line in logs[-1].read_text().splitlines()[-6:]:
            typer.echo(f"  {line}")


@schedule_app.command("run-now")
def schedule_run_now():
    """Start the scheduled job immediately (same environment as a timed run)."""
    from . import schedule as sch
    try:
        sch.run_now()
    except RuntimeError as e:
        typer.secho(str(e), fg="red"); raise typer.Exit(1)
    typer.echo("Started. Follow it with: jobpilot schedule status")


@schedule_app.command("remove")
def schedule_remove():
    """Remove the scheduled run."""
    from . import schedule as sch
    typer.echo("Removed." if sch.remove() else "Nothing to remove.")


def match_summary(c: dict) -> str:
    parts = []
    if c.get("rechecked_out"):
        parts.append(f"removed {c['rechecked_out']} from the shortlist")
    if c.get("screened_out"):
        loc = f" ({c['location_out']} for location)" if c.get("location_out") else ""
        parts.append(f"dropped {c['screened_out']} unscored jobs{loc}")
    parts.append(f"scored {c['scored']} with Claude, shortlisted {c['shortlisted']}")
    parts.append(f"{c.get('remaining', 0)} still need Claude")
    s = ", ".join(parts)
    return s[0].upper() + s[1:]


def _print_review_aids(packet):
    if packet.evidence_map:
        mark = {"covered": ("✓", "green"), "partial": ("~", "yellow"), "gap": ("✗", "red")}
        typer.secho("\n--- Evidence map (what this job screens for) ---", bold=True)
        for r in packet.evidence_map:
            sym, color = mark.get(r.get("status"), ("?", None))
            ev = (r.get("evidence") or [{}])[0]
            typer.secho(f"  {sym} ", fg=color, nl=False)
            typer.echo(f"{r.get('requirement')} [{r.get('priority')}]" + (f": {ev.get('source')}" if ev.get("source") else ""))
    if packet.ats_report:
        _print_ats(packet.ats_report, fixes=3)
    if packet.warnings:
        typer.secho("\nReview notes (don't block approval):", fg="yellow")
        for w in packet.warnings:
            typer.echo(f"  - {w}")
    if packet.profile_suggestions:
        typer.secho("\nWorth adding to profile.yaml, only if true:", fg="cyan")
        for x in packet.profile_suggestions:
            typer.echo(f"  - {x}")


def _print_ats(rep: dict, fixes: int = 10):
    from .ats_score import AtsReport
    r = AtsReport.model_validate(rep)
    color = "green" if r.score >= r.target_low else "yellow" if r.score >= r.target_low - 10 else "red"
    typer.secho(f"\n--- {r.summary()} ---", fg=color, bold=True)
    for c in r.categories:
        typer.echo(f"  {c.name:<17} {c.points:5.1f} / {c.max_points:<3.0f} {'; '.join(c.notes)[:90]}")
    if r.missing_unsupported:
        typer.echo("  Not in your profile (never added): " + ", ".join(r.missing_unsupported[:10]))
    for f in r.fixes[:fixes]:
        typer.echo(f"  - {f}")


@app.command("ats-score")
def ats_score_cmd(key: str, resume: str = typer.Option("", help="Score this file (.docx, .pdf, .md, .txt) "
                                                                  "instead of the job's tailored resume")):
    """ATS match score (0-100) for a job: the tailored resume, or any resume file you give."""
    from .ats_score import score
    from .profile import read_resume_text
    s, t = _ctx()
    job, _ = t.get_job(key)
    prof = _profile(s)
    if resume:
        p = Path(resume)
        text = p.read_text() if p.suffix.lower() in (".md", ".txt") else read_resume_text(p)
        rep = score(text, job, prof, docx_path=p if p.suffix.lower() == ".docx" else None,
                    max_summary_words=s.tailoring.max_summary_words,
                    target=(s.tailoring.ats_target_low, s.tailoring.ats_target_high))
    else:
        latest = t.latest_packet(key)
        if not latest:
            raise typer.BadParameter(f"no tailored resume for {key} yet: run jobpilot tailor '{key}', or pass --resume")
        _, packet, resume_file, _ = latest
        rep = score(packet.resume_markdown, job, prof, packet.evidence_map, docx_path=resume_file,
                    max_summary_words=s.tailoring.max_summary_words,
                    target=(s.tailoring.ats_target_low, s.tailoring.ats_target_high))
    _print_ats(rep.model_dump())


@app.command()
def stories(refresh: bool = typer.Option(False, help="Rebuild from profile.yaml, replacing your edits")):
    """Build your STAR/CAR interview story library (data/stories.yaml) from your profile."""
    from .prep import build_stories, stories_needing_results
    s, _ = _ctx()
    lib, created = build_stories(_profile(s), s, refresh=refresh)
    typer.echo(f"{'Built' if created else 'Using your existing'} {s.stories_path}: {len(lib.stories)} stories.")
    missing = stories_needing_results(lib)
    if missing:
        typer.secho("Stories without a recorded outcome (add one to the file if you can verify it):", fg="yellow")
        for m in missing:
            typer.echo(f"  - {m}")


@app.command("prep-kit")
def prep_kit_cmd(key: str, lab: Path = typer.Option(None, help="Your technical-learning-lab clone (default: "
                                                              "interview.lab_dir in config.yaml)"),
                 force: bool = typer.Option(False, help="Replace a prep kit already in the lab")):
    """Interview prep kit for technical-learning-lab: its mock-interview skill then practises with your real
    stories and gaps for this job."""
    from .labkit import export_prep_kit
    s, t = _ctx()
    try:
        out, notes = export_prep_kit(key, s, t, _profile(s), lab, force)
    except (ValueError, FileExistsError) as e:
        typer.secho(str(e), fg="red"); raise typer.Exit(1)
    for n in notes:
        typer.echo(f"  {n}")
    typer.echo(f"Wrote {out}")
    if lab or s.interview.lab_dir:
        typer.secho("In the lab, ask Claude: \"mock interview me for this role\" (it reads the prep kit).", fg="cyan")
    else:
        typer.echo("Set interview.lab_dir (jobpilot setup --lab-dir <path>) to hand it to technical-learning-lab.")


@app.command()
def prep(key: str):
    """Interview prep for a tailored job: same names/numbers as its resume, likely verification questions."""
    from .prep import interview_prep
    s, t = _ctx()
    out = interview_prep(key, s, t, _profile(s))
    typer.echo(f"Wrote {out}")


@app.command()
def consistency(no_github: bool = typer.Option(False, "--no-github", help="Only compare saved files")):
    """Compare your profile with your LinkedIn export, GitHub repos and portfolio (data/public/)."""
    from .consistency import check
    s, _ = _ctx()
    try:
        out = check(s, _profile(s), use_github=not no_github)
    except FileNotFoundError as e:
        typer.secho(str(e), fg="yellow"); raise typer.Exit(1)
    typer.echo(f"Wrote {out}")


def _print_blockers(packet):
    b = packet.blockers()
    if b:
        typer.secho("Blockers before approval:", fg="yellow")
        for x in b:
            typer.echo(f"  - {x}")
    else:
        typer.secho("No blockers.", fg="green")


def main() -> None:
    """Console entry point: the CLI, with "the user hasn't agreed to model calls" shown as a plain message."""
    from .llm import ConsentNeeded
    try:
        app()
    except ConsentNeeded as e:
        typer.secho(str(e), fg="yellow", err=True)
        raise SystemExit(3)


if __name__ == "__main__":
    main()

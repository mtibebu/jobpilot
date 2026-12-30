import json
import plistlib
import sys
from pathlib import Path

import pytest

from jobpilot import llm, matching, schedule
from jobpilot.config import LLM, Settings
from jobpilot.db import Tracker
from jobpilot.models import Job, MatchResult, Profile, Status
from jobpilot.runlock import AlreadyRunning, run_lock

PROFILE = Profile(name="T", skills=["Python", "RAG", "LLM agents"])


def mk_jobs(t: Tracker, n: int):
    for i in range(n):
        t.upsert_job(Job(source="manual", external_id=str(i), company=f"Co{i}", title="Applied AI Architect",
                         url="u", description="Python RAG LLM agents"))


def ok_result():
    return MatchResult(score=85, matched_skills=[], missing_skills=[], seniority_fit="ok", rationale="",
                       company_type="ai_lab")


# ---------- match stops at the usage limit --------------------------------------------
def test_match_stops_at_limit_and_resumes_next_run(tmp_path, monkeypatch):
    t = Tracker(tmp_path / "t.db")
    mk_jobs(t, 6)
    s = Settings(llm=LLM(concurrency=1))
    s.targets.roles = ["Applied AI Architect"]
    calls = []

    def score(job, profile, settings):
        calls.append(job.company)
        if len(calls) == 3:
            raise llm.UsageLimitError("Claude usage limit reached", reset_hint="5pm")
        if len(calls) > 3:
            raise AssertionError("kept calling after the limit")
        return matching.apply_preferences(ok_result(), settings.targets.preferences)
    monkeypatch.setattr(matching, "score_job", score)
    logs = []
    c = matching.run_matching(s, t, PROFILE, log=logs.append)
    assert c["scored"] == 2 and c["stopped_for_limit"] == 1 and c["remaining"] == 4
    assert len(calls) == 3                                  # nothing launched after the limit
    assert any("usage limit reached (resets 5pm)" in l for l in logs)
    assert any("4 jobs still to score" in l and "after it resets (5pm)" in l for l in logs)

    # next day: limit is gone, only the 4 unscored jobs are scored
    calls.clear()
    monkeypatch.setattr(matching, "score_job", lambda j, p, st: calls.append(j.company) or
                        matching.apply_preferences(ok_result(), st.targets.preferences))
    c = matching.run_matching(s, t, PROFILE, log=lambda *_: None)
    assert c["scored"] == 4 and c["remaining"] == 0 and not c.get("stopped_for_limit")
    assert len(calls) == 4 and len(t.list_jobs([Status.SHORTLISTED])) == 6


def test_claude_code_usage_limit_is_recognized(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(f"#!{sys.executable}\nimport json,sys\nsys.stdin.read()\n"
                   "print(json.dumps({'type':'result','is_error':True,"
                   "'result':'Claude usage limit reached. Your limit will reset at 5pm (America/New_York).'}))\n"
                   "sys.exit(1)\n")
    exe.chmod(0o755)
    llm.configure(LLM(backend="claude_code", claude_path=str(exe), timeout_s=30))
    try:
        with pytest.raises(llm.UsageLimitError) as e:
            llm.structured("m", "s", "u", MatchResult)
        assert e.value.reset_hint.startswith("5pm")
    finally:
        llm.configure(LLM())


def test_login_error_is_not_a_usage_limit():
    assert llm.as_usage_limit("Not logged in · Please run /login") is None
    assert llm.as_usage_limit("You've hit your limit · resets 3am").reset_hint == "3am"


def test_pipeline_skips_tailoring_after_limit(tmp_path, monkeypatch):
    from jobpilot import pipeline
    monkeypatch.setattr(pipeline, "load_profile", lambda p: PROFILE)
    monkeypatch.setattr(pipeline, "run_matching", lambda *a, **k: {"scored": 1, "stopped_for_limit": 1})
    import jobpilot.tailor as tailor
    monkeypatch.setattr(tailor, "build_packet", lambda *a, **k: (_ for _ in ()).throw(AssertionError("tailored")))
    r = pipeline.run(Settings(), Tracker(tmp_path / "t.db"), skip_discover=True, log=lambda *_: None)
    assert r["stopped_for_limit"] and r["queued"] == []


# ---------- lock -----------------------------------------------------------------------
def test_run_lock_blocks_second_run(tmp_path):
    with run_lock(tmp_path):
        with pytest.raises(AlreadyRunning):
            with run_lock(tmp_path):
                pass
    with run_lock(tmp_path):        # released afterwards
        pass


# ---------- schedule -------------------------------------------------------------------
def test_parse_times():
    assert schedule.parse_times(["7:30", "13:05", "07:30"]) == [(7, 30), (13, 5)]
    with pytest.raises(ValueError):
        schedule.parse_times(["25:00"])


def test_plist_contents(tmp_path):
    d = schedule.build_plist(tmp_path / "proj", tmp_path / "proj/config.yaml", [(7, 30), (18, 0)], True,
                             "claude", tmp_path / "logs", python="/usr/bin/python3")
    assert d["Label"] == "com.jobpilot.match"
    assert d["ProgramArguments"] == ["/usr/bin/python3", "-m", "jobpilot.cli", "scheduled-run", "--discover"]
    assert d["StartCalendarInterval"] == [{"Hour": 7, "Minute": 30}, {"Hour": 18, "Minute": 0}]
    assert d["EnvironmentVariables"]["JOBPILOT_CONFIG"].endswith("config.yaml")
    assert "/usr/bin" in d["EnvironmentVariables"]["PATH"].split(":")
    assert d["WorkingDirectory"].endswith("proj") and d["RunAtLoad"] is False
    plistlib.dumps(d)                                # valid plist


def test_install_off_macos_gives_cron_line(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule.sys, "platform", "linux")
    with pytest.raises(RuntimeError) as e:
        schedule.install(tmp_path, tmp_path / "config.yaml", ["07:30"], False, "claude", tmp_path / "logs")
    assert "30 7 * * *" in str(e.value) and "scheduled-run" in str(e.value)


def test_status_when_not_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "plist_path", lambda: tmp_path / "none.plist")
    assert schedule.status() == {"installed": False}


def test_scheduled_run_logs_and_exits_75_at_limit(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import jobpilot.cli as cli
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"data_dir: {tmp_path}/data\nprofile_path: {tmp_path}/profile.yaml\n")
    (tmp_path / "profile.yaml").write_text("name: T\nskills: [Python]\n")
    monkeypatch.setenv("JOBPILOT_CONFIG", str(cfg))
    monkeypatch.setattr(matching, "run_matching", lambda *a, **k: {"scored": 3, "shortlisted": 1, "screened_out": 2,
                                                                   "remaining": 9, "stopped_for_limit": 1})
    notes = []
    monkeypatch.setattr(schedule, "notify", lambda title, msg: notes.append(msg))
    r = CliRunner().invoke(cli.app, ["scheduled-run"])
    assert r.exit_code == 75, r.output
    logs = list((tmp_path / "data/logs").glob("run-*.log"))
    assert len(logs) == 1 and "9 still need Claude (stopped at usage limit)" in logs[0].read_text()
    assert notes and "scored 3 with Claude" in notes[0]


# ---------- launchd behaviour (simulated) ----------------------------------------------
class FakeLaunchd:
    """Just enough launchctl: enable/disable state, bootstrap failures, a lying `load`, kickstart."""
    def __init__(self, bootstrap_failures=0, disabled=False, load_lies=False, bootstrap_always_fails=False):
        self.loaded = False
        self.disabled = disabled
        self.bootstrap_failures = bootstrap_failures
        self.bootstrap_always_fails = bootstrap_always_fails
        self.load_lies = load_lies
        self.calls = []
        self.kicked = 0

    def __call__(self, *args):
        import subprocess
        self.calls.append(args)
        cmd = args[0]
        ok = lambda out="": subprocess.CompletedProcess(args, 0, out, "")
        bad = lambda err: subprocess.CompletedProcess(args, 5, "", err)
        if cmd == "print":
            return ok() if self.loaded else bad('Could not find service "com.jobpilot.match" in domain for user gui: 501')
        if cmd == "enable":
            self.disabled = False; return ok()
        if cmd == "bootstrap":
            if self.bootstrap_always_fails or self.disabled:
                return bad("Bootstrap failed: 5: Input/output error")
            if self.bootstrap_failures:
                self.bootstrap_failures -= 1
                return bad("Bootstrap failed: 5: Input/output error")
            self.loaded = True; return ok()
        if cmd == "load":
            if self.load_lies:
                return subprocess.CompletedProcess(args, 0, "", "Load failed: 5: Input/output error")
            self.loaded = True; return ok()
        if cmd == "bootout":
            self.loaded = False; return ok()
        if cmd == "kickstart":
            if not self.loaded:
                return bad('Could not find service "com.jobpilot.match" in domain for user gui: 501')
            self.kicked += 1; return ok()
        raise AssertionError(args)


@pytest.fixture
def mac(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule.sys, "platform", "darwin")
    monkeypatch.setattr(schedule, "plist_path", lambda: tmp_path / "LaunchAgents" / "com.jobpilot.match.plist")
    monkeypatch.setattr(schedule.time, "sleep", lambda s: None)
    monkeypatch.setattr(schedule.shutil, "which", lambda name: None)       # no plutil/osascript in tests
    monkeypatch.setattr(schedule.os, "getuid", lambda: 501)

    def use(fake):
        monkeypatch.setattr(schedule, "_launchctl", fake)
        return fake
    return use


def _install(tmp_path):
    return schedule.install(tmp_path / "proj", tmp_path / "proj/config.yaml", ["07:30"], False, "claude",
                            tmp_path / "logs")


def test_run_now_before_install_says_install_first(tmp_path, mac):
    fake = mac(FakeLaunchd())
    with pytest.raises(RuntimeError, match="isn't installed yet.*schedule install"):
        schedule.run_now()
    assert fake.kicked == 0


def test_install_retries_while_old_copy_unloads(tmp_path, mac):
    fake = mac(FakeLaunchd(bootstrap_failures=2))
    p = _install(tmp_path)
    assert fake.loaded and p.exists()
    schedule.run_now()
    assert fake.kicked == 1


def test_install_reenables_a_disabled_job(tmp_path, mac):
    fake = mac(FakeLaunchd(disabled=True))
    _install(tmp_path)
    assert fake.loaded
    assert [c[0] for c in fake.calls].index("enable") < [c[0] for c in fake.calls].index("bootstrap")


def test_install_reports_failure_even_when_load_claims_success(tmp_path, mac):
    fake = mac(FakeLaunchd(bootstrap_always_fails=True, load_lies=True))
    with pytest.raises(RuntimeError, match="(?s)didn't load the job.*Input/output error.*Login Items"):
        _install(tmp_path)
    assert not fake.loaded


def test_run_now_loads_an_installed_but_unloaded_job(tmp_path, mac):
    fake = mac(FakeLaunchd())
    _install(tmp_path)
    fake.loaded = False                          # e.g. after a reboot with a failed load
    schedule.run_now()
    assert fake.loaded and fake.kicked == 1


def test_reinstall_unloads_then_loads(tmp_path, mac):
    fake = mac(FakeLaunchd())
    _install(tmp_path)
    fake.calls.clear()
    schedule.install(tmp_path / "proj", tmp_path / "proj/config.yaml", ["06:00", "18:00"], True, "claude",
                     tmp_path / "logs")
    names = [c[0] for c in fake.calls]
    assert names.index("bootout") < names.index("bootstrap") and fake.loaded
    st = schedule.status()
    assert st["times"] == ["06:00", "18:00"] and st["discover"] and st["loaded"]
    assert schedule.remove() and not fake.loaded and schedule.status() == {"installed": False}


def test_schedule_ignores_source_folder_in_workspace(tmp_path):
    from jobpilot.schedule import build_plist
    d = build_plist(tmp_path, tmp_path / "config.yaml", [(1, 30)], True, "claude", tmp_path)
    assert d["EnvironmentVariables"]["PYTHONSAFEPATH"] == "1"

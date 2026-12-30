"""Run `match` (optionally `discover` first) on a schedule on your own Mac, via launchd.

It runs locally because it needs your Claude Code login and your local tracker. A run that hits your plan's
usage limit stops cleanly; the next scheduled run continues with whatever is still unscored.
The job runs only while you're logged in and the Mac is awake; launchd runs a missed time when it wakes.
"""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

LABEL = "com.jobpilot.match"


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def parse_times(times: list[str]) -> list[tuple[int, int]]:
    out = []
    for t in times:
        m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", t.strip())
        if not m:
            raise ValueError(f"'{t}' isn't a time like 07:30")
        out.append((int(m.group(1)), int(m.group(2))))
    return sorted(set(out))


def _path_env(claude_path: str) -> str:
    """launchd starts jobs with a bare PATH; include where claude, node and python live."""
    dirs: list[str] = []
    for exe in (shutil.which(claude_path), shutil.which("node"), sys.executable):
        if exe:
            d = str(Path(exe).resolve().parent)
            if d not in dirs:
                dirs.append(d)
            d2 = str(Path(exe).parent)          # e.g. a symlink dir such as ~/.local/bin
            if d2 not in dirs:
                dirs.append(d2)
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"):
        if d not in dirs:
            dirs.append(d)
    return ":".join(dirs)


def build_plist(project_dir: Path, config_path: Path, times: list[tuple[int, int]], with_discover: bool,
                claude_path: str, log_dir: Path, python: str | None = None) -> dict:
    args = [python or sys.executable, "-m", "jobpilot.cli", "scheduled-run"]
    if with_discover:
        args.append("--discover")
    return {
        "Label": LABEL,
        "ProgramArguments": args,
        "WorkingDirectory": str(project_dir),
        "EnvironmentVariables": {"JOBPILOT_CONFIG": str(config_path), "PATH": _path_env(claude_path),
                                 # don't let a jobpilot/ source folder in the workspace shadow this install
                                 "PYTHONSAFEPATH": "1"},
        "StartCalendarInterval": [{"Hour": h, "Minute": m} for h, m in times],
        "StandardOutPath": str(log_dir / "launchd.log"),
        "StandardErrorPath": str(log_dir / "launchd.log"),
        "RunAtLoad": False,
        "ProcessType": "Background",
    }


def _launchctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _service() -> str:
    return f"{_domain()}/{LABEL}"


def is_loaded() -> bool:
    return sys.platform == "darwin" and _launchctl("print", _service()).returncode == 0


def _wait(cond, timeout_s: float = 5.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.25)
    return cond()


def _load(p: Path) -> None:
    """Load the job into your login session and confirm launchd really has it.
    (`launchctl load` can report success when it failed, so success is checked, not assumed.)"""
    _launchctl("enable", _service())                     # a previously disabled job stays off otherwise
    errors = []
    for attempt in range(3):
        r = _launchctl("bootstrap", _domain(), str(p))
        if is_loaded():
            return
        errors.append((r.stderr or r.stdout).strip())
        time.sleep(1.0 + attempt)                        # an unload that's still finishing makes this fail
    r = _launchctl("load", "-w", str(p))                 # older macOS
    if _wait(is_loaded, 3):
        return
    errors.append((r.stderr or r.stdout).strip())
    detail = next((e for e in reversed(errors) if e), "no error text")
    lint = subprocess.run(["plutil", "-lint", str(p)], capture_output=True, text=True) \
        if shutil.which("plutil") else None
    hint = ""
    if lint is not None and lint.returncode != 0:
        hint = f"\nThe job file is invalid: {lint.stdout.strip()}"
    elif "5: Input/output error" in detail or "Operation not permitted" in detail:
        hint = ("\nCheck System Settings > General > Login Items & Extensions and make sure background "
                "items for Python / your terminal are allowed, then run schedule install again.")
    raise RuntimeError(f"launchd didn't load the job: {detail}{hint}")


def install(project_dir: Path, config_path: Path, times: list[str], with_discover: bool, claude_path: str,
            log_dir: Path) -> Path:
    if sys.platform != "darwin":
        raise RuntimeError("schedule install uses macOS launchd. On Linux, add this to `crontab -e`:\n"
                           + cron_line(project_dir, config_path, parse_times(times), with_discover))
    log_dir.mkdir(parents=True, exist_ok=True)
    data = build_plist(project_dir, config_path, parse_times(times), with_discover, claude_path, log_dir)
    p = plist_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    if is_loaded():                                      # replacing an earlier install
        _launchctl("bootout", _service())
        _wait(lambda: not is_loaded(), 10)
    with open(p, "wb") as fh:
        plistlib.dump(data, fh)
    _load(p)
    return p


def remove() -> bool:
    p = plist_path()
    if is_loaded():
        _launchctl("bootout", _service())
        _wait(lambda: not is_loaded(), 10)
    if not p.exists():
        return False
    p.unlink()
    return True


def run_now() -> None:
    p = plist_path()
    if not p.exists():
        raise RuntimeError("the schedule isn't installed yet. Install it first: jobpilot schedule install --at 07:30")
    if not is_loaded():                                  # installed but not loaded (e.g. after a failed load)
        _load(p)
    r = _launchctl("kickstart", _service())
    if r.returncode != 0:
        raise RuntimeError(f"couldn't start it: {(r.stderr or r.stdout).strip()}")


def status() -> dict:
    p = plist_path()
    if not p.exists():
        return {"installed": False}
    with open(p, "rb") as fh:
        data = plistlib.load(fh)
    loaded = is_loaded()
    times = [f"{t['Hour']:02d}:{t['Minute']:02d}" for t in data.get("StartCalendarInterval", [])]
    return {"installed": True, "loaded": loaded, "times": times, "plist": str(p),
            "discover": "--discover" in data.get("ProgramArguments", []),
            "project": data.get("WorkingDirectory", "")}


def cron_line(project_dir: Path, config_path: Path, times: list[tuple[int, int]], with_discover: bool) -> str:
    cmd = (f"cd {project_dir} && JOBPILOT_CONFIG={config_path} {sys.executable} -m jobpilot.cli scheduled-run"
           + (" --discover" if with_discover else ""))
    return "\n".join(f"{m} {h} * * * {cmd}" for h, m in times)


def notify(title: str, message: str) -> None:
    """Best-effort macOS notification."""
    if sys.platform != "darwin" or not shutil.which("osascript"):
        return
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.run(["osascript", "-e", f'display notification "{esc(message)}" with title "{esc(title)}"'],
                   capture_output=True)


def run_log_path(log_dir: Path) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / f"run-{datetime.now():%Y%m%d-%H%M}.log"

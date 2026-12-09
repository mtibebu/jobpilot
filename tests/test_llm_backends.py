import json
import os
import stat
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from jobpilot import llm
from jobpilot.config import LLM, Settings

FAKE = r'''#!{python}
import json, os, sys
from pathlib import Path
log = Path(os.environ["FAKE_CLAUDE_LOG"])
calls = json.loads(log.read_text()) if log.exists() else []
calls.append({{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.getcwd(),
              "has_api_key": "ANTHROPIC_API_KEY" in os.environ}})
log.write_text(json.dumps(calls))
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if mode == "fail":
    print(json.dumps({{"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}}))
    sys.exit(1)
if mode == "retry" and len(calls) == 1:
    print(json.dumps({{"type": "result", "is_error": False, "result": "I can't do that"}}))
    sys.exit(0)
print(json.dumps({{"type": "result", "is_error": False, "result": "",
                  "structured_output": {{"score": 88, "label": "strong"}}, "total_cost_usd": 0.01}}))
'''


class Out(BaseModel):
    score: int
    label: str


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "calls.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    llm.configure(LLM(backend="claude_code", claude_path=str(exe), timeout_s=30))
    yield lambda: json.loads(log.read_text())
    llm.configure(LLM())


def test_claude_code_structured_call(fake_claude, tmp_path):
    out = llm.structured("claude-sonnet-5-5", "You score jobs.", "JOB TEXT HERE", Out)
    assert out == Out(score=88, label="strong")
    [call] = fake_claude()
    a = call["argv"]
    assert a[:3] == ["-p", "--output-format", "json"]
    assert a[a.index("--model") + 1] == "claude-sonnet-5-5"
    assert a[a.index("--system-prompt") + 1] == "You score jobs."
    assert a[a.index("--permission-mode") + 1] == "dontAsk"
    assert json.loads(a[a.index("--json-schema") + 1])["required"] == ["score", "label"]
    assert call["stdin"] == "JOB TEXT HERE"                 # prompt via stdin, not argv
    assert call["has_api_key"] is False                      # subscription, not the API key
    assert Path(call["cwd"]).name.startswith("jobpilot-cc-")  # isolated from project CLAUDE.md/hooks
    assert "--bare" not in a                                 # bare mode would ignore the subscription login
    # no user MCP servers (e.g. Serena), plugins, hooks, skills or tools; nothing saved to session history
    for flag in ("--strict-mcp-config", "--safe-mode", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in a, flag
    assert a[a.index("--tools") + 1] == ""
    assert "--mcp-config" not in a


def test_claude_code_keeps_api_key_when_told(fake_claude):
    llm.configure(llm.cfg().model_copy(update={"ignore_api_key": False}))
    llm.structured("m", "s", "u", Out)
    assert fake_claude()[0]["has_api_key"] is True


def test_claude_code_retries_once_without_structured_output(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "retry")
    assert llm.structured("m", "s", "first", Out).score == 88
    calls = fake_claude()
    assert len(calls) == 2 and "previous answer was rejected" in calls[1]["stdin"]


def test_claude_code_failure_surfaces_reason(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    with pytest.raises(llm.LLMError, match="run /login"):
        llm.structured("m", "s", "u", Out)


def test_missing_cli_is_a_clear_error(tmp_path):
    llm.configure(LLM(backend="claude_code", claude_path=str(tmp_path / "nope")))
    try:
        with pytest.raises(llm.LLMError, match="not found"):
            llm.structured("m", "s", "u", Out)
    finally:
        llm.configure(LLM())


def test_api_only_features_refuse_on_claude_code(fake_claude, tmp_path):
    with pytest.raises(llm.LLMError, match="backend: api"):
        llm.client()
    from jobpilot.agent import run
    from jobpilot.db import Tracker
    s = Settings(llm=LLM(backend="claude_code"))
    with pytest.raises(llm.LLMError, match="jobpilot run"):
        run(s, Tracker(tmp_path / "t.db"))


def test_config_selects_backend(tmp_path):
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(f"data_dir: {tmp_path}/data\nllm: {{backend: claude_code, concurrency: 2}}\n")
    from jobpilot.config import load_settings
    s = load_settings(cfgfile)
    try:
        assert s.llm.backend == "claude_code" and llm.backend() == "claude_code"
    finally:
        llm.configure(LLM())

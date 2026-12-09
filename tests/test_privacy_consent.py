"""profile-import must say where the resume goes and send nothing without consent."""
from typer.testing import CliRunner

from jobpilot import cli, llm, profile


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    CliRunner().invoke(cli.app, ["init", str(tmp_path)])
    resume = tmp_path / "resume.md"
    resume.write_text("# Alex Rivera\nData Scientist\n")
    calls = []
    monkeypatch.setattr(profile, "import_resume", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(SystemExit(0)))
    return resume, calls


def test_profile_import_sends_nothing_without_consent(tmp_path, monkeypatch):
    resume, calls = _setup(tmp_path, monkeypatch)
    r = CliRunner().invoke(cli.app, ["profile-import", str(resume)])
    assert r.exit_code == 2
    assert "Anthropic" in r.output and "Nothing sent" in r.output
    assert calls == []


def test_profile_import_declined_interactively(tmp_path, monkeypatch):
    resume, calls = _setup(tmp_path, monkeypatch)
    import types
    monkeypatch.setattr(cli, "sys", types.SimpleNamespace(stdin=types.SimpleNamespace(isatty=lambda: True)))
    r = CliRunner().invoke(cli.app, ["profile-import", str(resume)], input="n\n")
    assert r.exit_code == 1 and "Send it?" in r.output and "Nothing sent" in r.output
    assert calls == []


def test_profile_import_with_yes_proceeds(tmp_path, monkeypatch):
    resume, calls = _setup(tmp_path, monkeypatch)
    CliRunner().invoke(cli.app, ["profile-import", str(resume), "--yes"])
    assert len(calls) == 1


def test_destination_names_custom_endpoint(monkeypatch):
    from jobpilot.config import LLM
    llm.configure(LLM(backend="api"))
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    assert "api.anthropic.com" in llm.destination()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://proxy.example.com")
    d = llm.destination()
    assert "proxy.example.com" in d and "operator" in d
    llm.configure(LLM(backend="claude_code"))
    assert "Claude account" in llm.destination()
    llm.configure(LLM())

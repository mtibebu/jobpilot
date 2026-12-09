"""profile-import must say where the resume goes and send nothing without consent."""
from typer.testing import CliRunner

from jobpilot import cli, llm, profile


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "_consent_override", False)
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


def _no_consent(monkeypatch):
    from jobpilot.config import LLM
    monkeypatch.setattr(llm, "_consent_override", False)
    llm.configure(LLM(backend="api"))


def test_model_calls_refused_until_user_agrees(monkeypatch):
    import pytest
    from pydantic import BaseModel
    _no_consent(monkeypatch)
    sent = []
    monkeypatch.setattr(llm, "_api_structured", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(llm, "_api_create", lambda **k: sent.append(k))

    class X(BaseModel):
        ok: bool
    for call in (lambda: llm.structured("m", "s", "resume text", X), lambda: llm.text("m", "s", "resume text"),
                 lambda: llm.client()):
        with pytest.raises(llm.ConsentNeeded) as e:
            call()
        assert "Nothing has been sent" in str(e.value)
    assert sent == []
    with llm.allowed_once():
        llm.structured("m", "s", "u", X)
    assert len(sent) == 1
    with pytest.raises(llm.ConsentNeeded):
        llm.structured("m", "s", "u", X)        # allowed_once doesn't persist
    from jobpilot.config import LLM
    llm.configure(LLM(backend="api", data_consent=True))
    llm.structured("m", "s", "u", X)
    assert len(sent) == 2
    llm.configure(LLM())


def test_setup_records_and_revokes_consent(tmp_path, monkeypatch):
    from jobpilot.config import load_settings
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    r = CliRunner().invoke(cli.app, ["setup", "--role", "Data Scientist"])
    assert "not allowed yet" in r.output
    r = CliRunner().invoke(cli.app, ["setup", "--allow-model-calls"])
    assert "model calls allowed" in r.output
    assert load_settings(tmp_path / "config.yaml").llm.data_consent is True
    CliRunner().invoke(cli.app, ["setup", "--no-model-calls"])
    assert load_settings(tmp_path / "config.yaml").llm.data_consent is False


def test_pipeline_and_matching_stop_before_sending(tmp_path, monkeypatch):
    import pytest
    from jobpilot import pipeline
    _no_consent(monkeypatch)
    monkeypatch.setattr(pipeline, "discover", lambda *a, **k: pytest.fail("ran before the consent check"))
    with pytest.raises(llm.ConsentNeeded):
        pipeline.run(object(), object())


def test_main_prints_plain_message(monkeypatch, capsys):
    import pytest
    def boom():
        raise llm.ConsentNeeded("ask the user first")
    monkeypatch.setattr(cli, "app", boom)
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 3 and "ask the user first" in capsys.readouterr().err

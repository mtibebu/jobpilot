"""Setting up from a conversation: an AI assistant turns plain answers into validated settings."""
import yaml
from typer.testing import CliRunner

from jobpilot import cli, workspace

run = CliRunner().invoke


def test_workspace_resolution(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("JOBPILOT_HOME", raising=False)
    monkeypatch.delenv("JOBPILOT_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    assert workspace.home() == tmp_path / "jobpilot"                       # default
    (tmp_path / "config.yaml").write_text("{}")
    assert workspace.home() == tmp_path                                     # a clone with its own config
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path / "elsewhere"))
    assert workspace.config_path() == tmp_path / "elsewhere" / "config.yaml"


def test_init_and_setup_from_plain_answers(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path / "ws"))
    monkeypatch.delenv("JOBPILOT_CONFIG", raising=False)
    out = run(cli.app, ["init"])
    assert out.exit_code == 0 and (tmp_path / "ws" / "config.yaml").exists()
    assert "data/" in (tmp_path / "ws" / ".gitignore").read_text()
    out = run(cli.app, ["setup", "--role", "Machine Learning Engineer", "--area", "Austin, TX", "--remote",
                        "--min-base", "180000", "--rsus", "--avoid-type", "consulting", "--industry", "healthcare",
                        "--exclude-company", "Acme Corp", "--company", "Anthropic:greenhouse:anthropic",
                        "--board", "techstars=https://jobs.techstars.com/jobs?q=ml"])
    assert out.exit_code == 0, out.output
    assert "On-site/hybrid in: Austin, TX" in out.output and "base $180,000+" in out.output
    text = (tmp_path / "ws" / "config.yaml").read_text()
    assert "# where on-site/hybrid works for you" in text                   # comments kept
    d = yaml.safe_load(text)
    assert d["targets"]["roles"] == ["Machine Learning Engineer"]
    assert d["targets"]["preferences"]["exclude_company_types"] == ["consulting"]
    assert d["companies"] == [{"name": "Anthropic", "ats": "greenhouse", "slug": "anthropic"}]
    assert d["browser_boards"]["techstars"] == ["https://jobs.techstars.com/jobs?q=ml"]
    # only what's passed changes; lists that add don't duplicate
    out = run(cli.app, ["setup", "--add-role", "Solutions Architect", "--exclude-company", "Acme Corp"])
    d = yaml.safe_load((tmp_path / "ws" / "config.yaml").read_text())
    assert d["targets"]["roles"] == ["Machine Learning Engineer", "Solutions Architect"]
    assert d["targets"]["exclude_companies"] == ["Acme Corp"]
    assert d["targets"]["location"]["onsite_areas"] == ["Austin, TX"]


def test_bad_values_are_rejected_and_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    run(cli.app, ["init"])
    before = (tmp_path / "config.yaml").read_text()
    assert run(cli.app, ["setup", "--prefer-type", "nonsense"]).exit_code != 0
    assert run(cli.app, ["setup", "--company", "Acme:workday:acme"]).exit_code != 0
    out = run(cli.app, ["config", "set", "targets.preferences.preferred_min_base_usd", "lots"])
    assert out.exit_code == 1 and "Not saved" in out.output
    assert (tmp_path / "config.yaml").read_text() == before


def test_config_get_set_and_profile_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBPILOT_HOME", str(tmp_path))
    run(cli.app, ["init"])
    assert run(cli.app, ["config", "set", "targets.location.home_states", '["TX"]']).exit_code == 0
    out = run(cli.app, ["config", "get", "targets.location.home_states"])
    assert '"TX"' in out.output
    out = run(cli.app, ["profile-schema"])
    assert '"experience"' in out.output and '"projects"' in out.output
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "profile.yaml").write_text("name: Alex Rivera\nemail: alex@example.com\nskills: [Python]\n")
    out = run(cli.app, ["profile-validate"])
    assert out.exit_code == 0 and "OK: Alex Rivera" in out.output and "phone" in out.output

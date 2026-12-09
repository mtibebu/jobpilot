"""Where your files live, and changing settings from a conversation.

Your workspace holds config.yaml and data/ (profile, tracker, tailored applications). It's kept apart from
JobPilot's code so updates (pip, git pull, a plugin update) never touch it. Found in this order:
  1. $JOBPILOT_HOME
  2. the current folder, if it has a config.yaml (running from a clone works as before)
  3. ~/jobpilot

`set_values` changes config.yaml in place (comments kept), and only after the result validates, so an agent
can turn "I'm in Austin, open to remote, want $180K+, no consulting firms" into settings safely.
"""
from __future__ import annotations

import io
import re
import os
from importlib import resources
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML


def home() -> Path:
    env = os.environ.get("JOBPILOT_HOME")
    if env:
        return Path(env).expanduser()
    if Path("config.yaml").exists():
        return Path.cwd()
    return Path.home() / "jobpilot"


def config_path() -> Path:
    env = os.environ.get("JOBPILOT_CONFIG")
    return Path(env).expanduser() if env else home() / "config.yaml"


def example_config() -> str:
    return resources.files("jobpilot").joinpath("templates/config.example.yaml").read_text()


def init(path: Path | None = None) -> tuple[Path, bool]:
    """Create the workspace with a starter config.yaml. Returns (config path, created)."""
    root = (path or home()).expanduser()
    cfg = root / "config.yaml"
    if cfg.exists():
        return cfg, False
    (root / "data" / "resumes").mkdir(parents=True, exist_ok=True)
    (root / "data" / "public").mkdir(parents=True, exist_ok=True)
    cfg.write_text(example_config())
    gi = root / ".gitignore"
    if not gi.exists():
        gi.write_text("# Your personal data: never commit or share it\ndata/\nconfig.yaml\n.env\n")
    return cfg, True


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 120
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def load_doc(cfg: Path):
    return _yaml().load(cfg.read_text()) if cfg.exists() else _yaml().load("{}")


def parse_value(text: str) -> Any:
    """'["Austin, TX"]' -> list, '180000' -> int, 'true' -> bool, 'Austin, TX' -> str (YAML rules)."""
    v = YAML(typ="safe").load(io.StringIO(text))
    return text if v is None and text.strip() not in ("", "null", "~") else v


def get_value(cfg: Path, dotted: str) -> Any:
    node = load_doc(cfg)
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(dotted)
        node = node[part]
    return node


def set_values(cfg: Path, changes: dict[str, Any], append: dict[str, list] | None = None) -> None:
    """Apply {'targets.location.onsite_areas': [...], ...}, plus list items to add without duplicates, then
    validate the whole config before writing. Raises ValueError (nothing written) if it doesn't validate."""
    from .config import Settings
    doc = load_doc(cfg)

    def parent_of(dotted: str):
        node = doc
        parts = dotted.split(".")
        for part in parts[:-1]:
            if part not in node or node[part] is None:
                node[part] = {}
            node = node[part]
        return node, parts[-1]

    for dotted, value in changes.items():
        node, last = parent_of(dotted)
        node[last] = value
    for dotted, items in (append or {}).items():
        node, last = parent_of(dotted)
        cur = list(node.get(last) or [])
        for it in items:
            if it not in cur:
                cur.append(it)
        node[last] = cur

    buf = io.StringIO()
    _yaml().dump(doc, buf)
    text = buf.getvalue()
    try:
        Settings.model_validate(YAML(typ="safe").load(text) or {})
    except Exception as e:                          # pydantic ValidationError, bad types
        raise ValueError(re.sub(r"\s*For further information.*", "", str(e))) from e
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(text)


def summary(settings) -> list[str]:
    """Your search settings in plain words, for confirming back to you."""
    t, loc, p = settings.targets, settings.targets.location, settings.targets.preferences
    out = [f"Roles: {', '.join(t.roles) or '(none yet)'}",
           f"On-site/hybrid in: {', '.join(loc.onsite_areas) or '(none: remote only)'}",
           f"US remote: {'yes' if loc.allow_us_remote else 'no'}"
           + (f"; also remote within {', '.join(loc.home_states)}" if loc.home_states else ""),
           f"Clearance held: {t.clearance.held}"]
    prefs = []
    if p.preferred_min_base_usd:
        prefs.append(f"base ${p.preferred_min_base_usd:,}+")
    if p.prefer_rsus:
        prefs.append("RSUs")
    if p.preferred_company_types:
        prefs.append("company types: " + ", ".join(p.preferred_company_types))
    if p.preferred_industries:
        prefs.append("industries: " + ", ".join(p.preferred_industries))
    out.append("Preferences (raise rank, don't filter): " + ("; ".join(prefs) or "(none)"))
    excl = list(p.exclude_company_types) + list(t.exclude_companies)
    out.append("Never: " + (", ".join(excl) or "(nothing excluded)"))
    out.append(f"Companies followed: {len(settings.companies)}; job sites: "
               + (", ".join(settings.browser_boards) or "(none)"))
    out.append(f"Model backend: {settings.llm.backend}; model calls "
               + ("allowed (the user agreed to send their profile and job postings to it)" if settings.llm.data_consent
                  else "not allowed yet: nothing is sent until the user agrees (--allow-model-calls)"))
    return out

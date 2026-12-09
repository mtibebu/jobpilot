"""Claude calls behind one interface, with two backends (set `llm.backend` in config.yaml).

api          Anthropic Messages API (ANTHROPIC_API_KEY). Structured output via a forced tool call.
claude_code  Local Claude Code CLI in non-interactive mode, using your own Claude subscription login.
             Structured output via `--json-schema`; the validated object arrives in `structured_output`.

Both backends validate the result with pydantic and retry once with the validation error.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import TYPE_CHECKING, TypeVar

from pydantic import BaseModel

if TYPE_CHECKING:
    from .config import LLM

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


class ConsentNeeded(LLMError):
    """Model calls would send the user's data to the backend, and they haven't agreed to that yet."""


class UsageLimitError(LLMError):
    """Your plan's usage limit (claude_code) or the API's rate/credit limit was reached. Retrying now won't
    help; run again after the limit resets. `reset_hint` is the reset time if the message gave one."""
    def __init__(self, message: str, reset_hint: str = ""):
        super().__init__(message)
        self.reset_hint = reset_hint


_LIMIT_RE = re.compile(
    r"usage limit|limit reached|limit will reset|out of (?:extra )?usage|weekly limit|session limit|"
    r"rate[ _-]?limit|too many requests|\b429\b|credit balance is too low|billing_error|"
    r"hit your limit|reached your limit", re.I)
_RESET_RE = re.compile(r"resets?\s+(?:at\s+|in\s+)?([^.\n|·]{2,40})", re.I)


def as_usage_limit(text: str) -> UsageLimitError | None:
    if not text or not _LIMIT_RE.search(text):
        return None
    m = _RESET_RE.search(text)
    return UsageLimitError(text.strip()[:300], m.group(1).strip() if m else "")


_cfg = None
_client = None
_consent_override = False     # tests only
_once = 0                     # >0 inside allowed_once()


def configure(cfg: "LLM") -> None:
    global _cfg
    _cfg = cfg


def cfg() -> "LLM":
    global _cfg
    if _cfg is None:
        from .config import LLM
        _cfg = LLM()
    return _cfg


def backend() -> str:
    return cfg().backend


def destination() -> str:
    """Plain-language description of where model calls (and the text in them) are sent."""
    base = os.environ.get("ANTHROPIC_BASE_URL", "").strip().rstrip("/")
    if base in ("https://api.anthropic.com", "https://api.anthropic.com/v1"):
        base = ""
    custom = f" through the custom endpoint {base} (set by ANTHROPIC_BASE_URL)" if base else ""
    if backend() == "claude_code":
        return (f"Anthropic, via the Claude Code CLI signed in to your Claude account{custom}; "
                "Anthropic's consumer terms and your Claude privacy settings apply")
    return (f"the Anthropic API{custom or ' (api.anthropic.com)'}, using your ANTHROPIC_API_KEY; "
            "Anthropic's commercial terms apply" + ("; the operator of that endpoint also receives it" if base else ""))


def consent_message() -> str:
    return ("JobPilot's model calls send your resume/profile text and job postings to " + destination() + ". "
            "Nothing has been sent. If that's OK, run `jobpilot setup --allow-model-calls` (an agent must ask "
            "you first); you can turn it off again with --no-model-calls.")


def check_consent() -> None:
    if not (cfg().data_consent or _consent_override or _once):
        raise ConsentNeeded(consent_message())


class allowed_once:
    """Allow model calls inside this block only (e.g. `profile-import --yes`), without saving consent."""
    def __enter__(self):
        global _once
        _once += 1

    def __exit__(self, *exc):
        global _once
        _once -= 1


# ---------------------------------------------------------------- public API
def structured(model: str, system: str, user: str, schema: type[T], max_tokens: int = 4000,
               tool_name: str = "submit") -> T:
    """Ask Claude for an object matching `schema`."""
    check_consent()
    if backend() == "claude_code":
        return _cc_structured(model, system, user, schema)
    return _api_structured(model, system, user, schema, max_tokens, tool_name)


def text(model: str, system: str, user: str, max_tokens: int = 4000) -> str:
    check_consent()
    if backend() == "claude_code":
        return _cc_call(model, system, user)["result"].strip()
    resp = _api_create(model=model, max_tokens=max_tokens, system=system,
                       messages=[{"role": "user", "content": user}])
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def j(o) -> str:
    return json.dumps(o, indent=1, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- api backend
def client():
    """Anthropic SDK client. Only valid on the api backend."""
    global _client
    check_consent()
    if backend() != "api":
        raise LLMError("This feature needs llm.backend: api (it uses the Messages API directly).")
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()          # reads ANTHROPIC_API_KEY
    return _client


def _api_create(**kw):
    import anthropic
    try:
        return client().messages.create(**kw)
    except anthropic.RateLimitError as e:          # the SDK has already retried with backoff
        raise UsageLimitError(f"API rate limit: {e}") from None
    except anthropic.APIStatusError as e:
        limit = as_usage_limit(str(e))
        if limit:
            raise limit from None
        raise


def _api_structured(model, system, user, schema, max_tokens, tool_name):
    tool = {"name": tool_name, "description": f"Return the {schema.__name__}.",
            "input_schema": schema.model_json_schema()}
    messages = [{"role": "user", "content": user}]
    for attempt in range(2):
        resp = _api_create(
            model=model, max_tokens=max_tokens, system=[{"type": "text", "text": system,
                                                         "cache_control": {"type": "ephemeral"}}],
            tools=[tool], tool_choice={"type": "tool", "name": tool_name}, messages=messages,
        )
        block = next(b for b in resp.content if b.type == "tool_use")
        try:
            return schema.model_validate(block.input)
        except Exception as e:
            if attempt:
                raise
            messages += [{"role": "assistant", "content": resp.content},
                         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": block.id,
                                                       "is_error": True, "content": f"Invalid: {e}. Call again."}]}]
    raise RuntimeError("unreachable")


# ---------------------------------------------------------------- claude_code backend
def _cc_env() -> dict[str, str]:
    env = dict(os.environ)
    if cfg().ignore_api_key:
        # An API key outranks the subscription login in Claude Code, so drop it to stay on the subscription.
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("ANTHROPIC_AUTH_TOKEN", None)
    return env


# Every call is a plain model call. Claude Code would otherwise load your own setup on each call: MCP servers
# from your user settings (Serena opened a dashboard per call), plugins, hooks, skills and CLAUDE.md.
ISOLATION_FLAGS = [
    "--strict-mcp-config",          # no MCP servers at all (none are passed with --mcp-config)
    "--safe-mode",                  # no CLAUDE.md, skills, plugins, hooks, custom commands; login unaffected
    "--tools", "",                  # no tools: scoring and tailoring only need the model
    "--disable-slash-commands",
    "--no-session-persistence",     # don't add a session per job to your Claude Code history
]


def _cc_command(model: str, system: str, schema: dict | None) -> list[str]:
    exe = shutil.which(cfg().claude_path) or cfg().claude_path
    cmd = [exe, "-p", "--output-format", "json", "--model", model,
           "--system-prompt", system,             # replace Claude Code's coding-agent prompt entirely
           "--permission-mode", "dontAsk",        # nothing that needs approval can run
           *ISOLATION_FLAGS]
    if schema is not None:
        cmd += ["--json-schema", json.dumps(schema)]
    return cmd


def _cc_call(model: str, system: str, user: str, schema: dict | None = None) -> dict:
    """One `claude -p` run. The prompt goes over stdin; the run happens in an empty temp directory so
    no project CLAUDE.md, hooks or MCP config from wherever you launched JobPilot get loaded."""
    with tempfile.TemporaryDirectory(prefix="jobpilot-cc-") as cwd:
        try:
            proc = subprocess.run(_cc_command(model, system, schema), input=user, capture_output=True,
                                  text=True, cwd=cwd, env=_cc_env(), timeout=cfg().timeout_s)
        except FileNotFoundError:
            raise LLMError(f"Claude Code CLI not found ('{cfg().claude_path}'). Install it, run `claude` once "
                           "and /login, or set llm.claude_path.") from None
        except subprocess.TimeoutExpired:
            raise LLMError(f"claude -p timed out after {cfg().timeout_s}s") from None
    out = (proc.stdout or "").strip()
    try:
        payload = json.loads(out.splitlines()[-1]) if out else {}
    except json.JSONDecodeError:
        payload = {}
    if proc.returncode != 0 or payload.get("is_error"):
        detail = str(payload.get("result") or (proc.stderr or out or "no output")).strip()
        limit = as_usage_limit(f"{detail}\n{proc.stderr or ''}")
        if limit:
            raise limit
        raise LLMError(f"claude -p failed (exit {proc.returncode}): {detail[:500]}")
    if not payload:
        raise LLMError(f"claude -p returned no JSON: {out[:300]}")
    return payload


def _cc_structured(model, system, user, schema: type[T]) -> T:
    js = schema.model_json_schema()
    prompt = user
    for attempt in range(2):
        payload = _cc_call(model, system, prompt, js)
        obj = payload.get("structured_output")
        try:
            if obj is None:
                raise ValueError("no structured_output in response "
                                 f"(result: {str(payload.get('result', ''))[:200]})")
            return schema.model_validate(obj)
        except Exception as e:
            if attempt:
                raise LLMError(f"Claude Code didn't return a valid {schema.__name__}: {e}") from None
            prompt = (f"{user}\n\nYour previous answer was rejected: {e}\n"
                      f"Return a complete, valid {schema.__name__}.")
    raise RuntimeError("unreachable")


def doctor() -> list[tuple[str, bool, str]]:
    """Checks for the configured backend: [(check, ok, detail)]."""
    checks: list[tuple[str, bool, str]] = []
    if backend() == "api":
        ok = bool(os.environ.get("ANTHROPIC_API_KEY"))
        checks.append(("ANTHROPIC_API_KEY set", ok, "" if ok else "export ANTHROPIC_API_KEY=..."))
        return checks
    exe = shutil.which(cfg().claude_path)
    checks.append(("Claude Code CLI found", bool(exe), exe or f"'{cfg().claude_path}' not on PATH"))
    if not exe:
        return checks
    v = subprocess.run([exe, "--version"], capture_output=True, text=True)
    checks.append(("claude --version", v.returncode == 0, (v.stdout or v.stderr).strip()))
    if os.environ.get("ANTHROPIC_API_KEY"):
        checks.append(("ANTHROPIC_API_KEY in environment", True,
                       "ignored for claude_code calls" if cfg().ignore_api_key
                       else "WARNING: it will be used instead of your subscription"))
    return checks

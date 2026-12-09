# Changelog

## 0.3.0 (2026-12)

- Privacy: `profile-import` now names where the resume goes (the model backend, or the `ANTHROPIC_BASE_URL` endpoint)
  and sends nothing without consent (`--yes` or an interactive yes). The skill tells the agent to explain this
  and get the user's agreement first; `doctor` and the README say what leaves your machine.
  **Behavior change:** scripts that run `profile-import` unattended must add `--yes`.

## 0.2.0 (2026-12)

First open-source release, on PyPI as `jobpilot-agent` (`pipx install jobpilot-agent`; the command is `jobpilot`).

- Claude Code plugin and agent skill: set up a search from your resume and plain-language preferences, then
  find, tailor, prep and track by asking. Codex plugin and AGENTS.md for other agents.
- ATS match score (0-100) modelled on resume match checkers, with a truthful ceiling; tailoring revises toward
  90-95 using only what the profile supports. `jobpilot ats-score`.
- `jobpilot setup`, `config show|get|set`, `profile-schema`, `profile-validate`, `where`; workspace outside the
  code (`$JOBPILOT_HOME`, default `~/jobpilot`).
- Location rules for any US area: home states from your areas, US regions by state membership.
- Discovery by roles and location across company boards and job sites, following boards found on job sites;
  any job site readable by name with general rules.
- `jobpilot prep-kit`: hands a role's interview prep to technical-learning-lab's mock-interview skill, in its
  prep-kit format, and indexes it in the lab's TRAINING.md.
- Evidence maps, fact checking with claim repair, AI-phrasing pass, interview prep, consistency check, drop and
  restore, closed-posting detection, human approval gate, daily schedule (macOS).
- Packaging: `python-multipart` is now a declared dependency (the dashboard's forms need it; CI failed without it).
  GitHub Actions workflow publishes to PyPI on each release via trusted publishing.

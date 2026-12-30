# Changelog

## 0.4.2 (2026-12)

0.4.1 was tagged but never published to PyPI; its fixes are in this release.

- Matching: a job whose listed location is in one of your areas is no longer hidden when scoring misreads its
  location. It's kept with a "Check location" flag. Any listed area counts, wherever your home address is.
- Schedule: the daily run always uses the installed release, even if the workspace has a `jobpilot/` source
  folder. Run `jobpilot schedule install` again (with your usual options) to update an existing schedule.

## 0.4.0 (2026-12)

- Privacy: JobPilot makes no model call until the user agrees that their profile and job postings may be sent
  to the model backend: `jobpilot setup --allow-model-calls` (stored as `llm.data_consent`; withdraw with
  `--no-model-calls`). Matching and `run` stop before sending anything; other commands say "Nothing has been
  sent". `profile-import --yes` covers that one import only.
- Skill: the "never uploaded or shared" promise is replaced by what actually leaves the machine and when.
  A new "Ask first" list covers installs, model-call consent, the daily schedule, signed-in browsers,
  bulk tailoring and `agent`, pipeline and settings changes, overwriting files, and deleting anything.
- The `jobpilot` command now runs `jobpilot.cli:main`, which prints the consent message instead of a traceback.

**Behavior change:** existing workspaces need `jobpilot setup --allow-model-calls` once before `match`,
`tailor`, `prep`, `run` or a scheduled run will call the model.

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

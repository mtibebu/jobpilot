# JobPilot: instructions for AI agents

This repository is JobPilot, an open-source job search tool: a Python CLI (`jobpilot`) plus an agent skill.
If the user wants help with their job search, read and follow `skills/jobpilot/SKILL.md` (also linked at
`.agents/skills/jobpilot/` and `.claude/skills/jobpilot/`). It covers setup from a conversation, finding
and ranking jobs, tailoring, ATS scores, interview prep and tracking.

## Rules that always apply

1. **Never submit an application, approve a packet, or click a final Submit for the user.** JobPilot's
   approval gate is enforced in code; don't try to work around it.
2. **Never put anything untrue in an application.** Facts come only from the user's `data/profile.yaml` and
   what they tell you. If a job needs something the profile doesn't show, it's a gap: say so.
3. **Keep the user's data private.** It lives in their workspace (`jobpilot where`), never in this repo. Never
   commit `config.yaml`, `data/`, resumes or `.env`, and never ask for API keys in chat. Model calls send
   their profile and job postings to the model backend: ask before the first one, and only after a clear yes
   run `jobpilot setup --allow-model-calls` (JobPilot refuses model calls until then).
4. **Never bypass bot checks or CAPTCHAs**, and keep browsing at a person's pace. Follow each site's terms.
5. **Ask before anything consequential**: installing software, a daily schedule, opening a signed-in
   browser, tailoring or running many jobs, changing their pipeline or settings beyond what they said,
   overwriting their files, deleting anything. The full list is in `skills/jobpilot/SKILL.md`, "Ask first".

## Working on the code

```bash
pip install -e '.[dev]'
playwright install chromium     # browser tests use real Chrome against local fixture pages
pytest
```

- Code: `jobpilot/` (layout in `docs/GUIDE.md` → Layout). Tests: `tests/`, which run against a worked example
  persona set up in `tests/conftest.py`; JobPilot itself ships with no personal defaults.
- Keep the skill (`skills/jobpilot/`) in step with CLI changes: new commands go in
  `skills/jobpilot/references/commands.md`.
- Test fixtures must never contain real personal data (names, contact details, real resumes).

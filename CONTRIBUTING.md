# Contributing to JobPilot

Thanks for helping. Useful contributions include new job-site readers, better ATS scoring heuristics, form
support for more application systems, location rules for more countries, and docs.

## Setup

```bash
git clone https://github.com/mtibebu/jobpilot && cd jobpilot
pip install -e '.[dev]'
playwright install chromium
pytest
```

## Ground rules

- **The approval gate stays.** Nothing may submit, approve or click Submit without the user's explicit approval
  of the exact content (`jobpilot/approval.py`). PRs that weaken it won't be merged.
- **No fabrication paths.** Tailoring may only use facts from the user's profile. Any feature that adds content
  must go through the fact check.
- **No bot-detection evasion.** No CAPTCHA solving, stealth plugins, fingerprint spoofing, or scraping of sites
  whose terms prohibit it. Browser readers work at a person's pace in a visible browser.
- **No personal data in the repo.** Fixtures use fictional people (see `tests/fixtures/sample_resume_before.md`).
  Saved pages used as fixtures must be logged-out pages with no account details.
- **Tests with every change.** Network calls are mocked (`httpx.MockTransport`); browser readers are tested in
  real Chrome against local fixture pages.

## Adding a job-site reader

Most sites work with the general rules (`ensure_board` in `jobpilot/sources/browser_boards.py`). If one doesn't,
run `jobpilot debug-board <name> '<url>'`, then add a `BoardSpec` with the site's job-link pattern, and a test
against a saved fixture page. Update the Sources table in `docs/GUIDE.md` and the skill if the user-facing
behaviour changes.

## Releasing

Releases go to PyPI as `jobpilot-agent` through `.github/workflows/publish.yml`, using PyPI trusted
publishing (no API token in the repo).

One-time setup:

1. On pypi.org, open *Your account → Publishing → Add a new pending publisher*: project name
   `jobpilot-agent`, owner `mtibebu`, repository `jobpilot`, workflow `publish.yml`, environment `pypi`.
   (Optionally the same on test.pypi.org with environment `testpypi`.)
2. In the GitHub repo, *Settings → Environments*, create `pypi` (and `testpypi` if used). Adding yourself as a
   required reviewer on `pypi` gives you one last confirmation before anything is uploaded.

Each release:

1. Bump `version` in `pyproject.toml` and add a `CHANGELOG.md` entry.
2. Commit, then tag and publish a GitHub release whose tag is `v<version>` (for example `v0.2.0`).
   The workflow runs the tests, checks the tag matches the version, builds, and uploads to PyPI.

To try the pipeline first, run the workflow by hand (*Actions → publish → Run workflow*) with target
`testpypi`.


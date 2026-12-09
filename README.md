# JobPilot

**An open-source AI job search agent that you run yourself, and that never applies without you.**

Tell it about yourself the way you'd tell a recruiter: hand it your resume and say *"ML engineer or solutions
architect roles, Austin or remote, $180K+, healthcare or fintech, no consulting firms."* JobPilot then:

- **finds** matching roles at any company: company job boards (Greenhouse, Lever, Ashby) through their public
  APIs, plus LinkedIn, Built In, TrueUp, Wellfound and VC portfolio boards searched by your roles and location;
- **ranks** them on real fit: skills, seniority, where you can work, clearance, and your preferences;
- **tailors** a resume and cover letter to each job that scores **90-95 on ATS match**, without a single claim
  your profile doesn't back;
- **stops for your approval** of the exact packet before anything is submitted, enforced in code;
- **preps** you for the screen (likely questions, your stories, the same names and numbers as your resume),
  hands each role to [technical-learning-lab](https://github.com/mtibebu/technical-learning-lab) for live mock
  interviews, and **tracks** every application to an offer.

It runs as a **Claude Code plugin** (or a skill for Codex and other agents) on top of a local command-line tool.
You talk; the agent runs the commands. Your data is stored on your machine; it's sent to your model provider
only after you agree, and to an employer only in an application you approved ([Privacy](#privacy)).

```
discover ─► match ──────────► tailor ──────────────► prepare form ─► ⛔ YOUR APPROVAL ─► submit ─────► track
company     free checks:      evidence map, resume,   reads the live    exact-content      visible       interviewing,
boards +    location, company, cover letter, ATS      employer form     hash, single-use   browser,      offer, ...
job sites   clearance; then    90-95, fact-check                                           you click
            model scores fit                                                               Submit
```

## Why it's different

**ATS 90-95, truthfully.** Most tools stop at "matches the keywords in the posting". JobPilot scores the resume
the way resume match checkers do: hard skills weighted by importance and repetition, job title, soft skills,
education, stated years, and whether the file even parses (contact line, standard headings, no tables or
graphics). Then it revises toward 90-95 using only what your profile supports. Skills you don't have are never
added; instead each report shows your **truthful ceiling** and names the gaps, so you know when a job is a
stretch. [More](docs/GUIDE.md#ats-match-score)

**Built for 2027-style screening.** Screeners now verify claims, compare you across LinkedIn and GitHub, and give
a resume a 6-second first scan. Every application starts from an evidence map (each requirement → your proof and
how it can be checked), gets an independent fact check that blocks approval on any unsupported or inflated claim,
and comes with interview prep that uses the exact names and numbers on the resume.

**You stay in control.** Approval is tied to a hash of the exact resume, cover letter and form answers; any edit
invalidates it, and each approval works once. By default JobPilot fills the form and you click Submit. It never
solves CAPTCHAs or disguises its browser, never uses LinkedIn Easy Apply, and never guesses work authorization,
sponsorship or demographic answers.

## Quick start

### With Claude Code (recommended)

```
/plugin install jobpilot --marketplace mtibebu/jobpilot
```

(On older Claude Code versions: `/plugin marketplace add mtibebu/jobpilot`, then `/plugin install jobpilot@jobpilot`.)

Then just ask:

> Set up my job search. Here's my resume [attach it]. I'm looking for senior ML engineer roles, in Austin or
> remote, ideally $180K+, at AI startups or in healthcare. No consulting firms.

The skill installs the CLI if needed (it asks first), builds your profile from the resume, turns your answers
into settings, reads them back to you, and runs the first search. Later: *"find new jobs"*, *"tailor the Acme
one"*, *"what's my ATS score for it?"*, *"prep me for the interview"*, *"what's in my pipeline?"*.

### With Codex or other agents

Clone the repo and open it in your agent. [AGENTS.md](AGENTS.md) and the skill in `.agents/skills/jobpilot/` tell
it how to drive JobPilot. Codex can also install it as a plugin (`.codex-plugin/`). See [PLATFORMS.md](PLATFORMS.md)
for Claude Desktop, ChatGPT and others.

### From the terminal

```bash
pipx install jobpilot-agent     # Python 3.11+; the command is still `jobpilot`
playwright install chromium                             # for job sites and form filling
export ANTHROPIC_API_KEY=...                            # or: jobpilot setup --backend claude_code

jobpilot init                                           # your workspace: ~/jobpilot
jobpilot profile-import resume.pdf                      # sends it to your model backend, asks first; -> data/profile.yaml
jobpilot setup --role "Machine Learning Engineer" --area "Austin, TX" --remote \
               --min-base 180000 --industry healthcare --avoid-type consulting
jobpilot discover && jobpilot match                     # find and shortlist
jobpilot tailor '<key>'                                 # resume + cover letter, ATS 90-95, fact-checked
jobpilot review                                         # read it, approve it (only you can)
jobpilot submit '<key>'                                 # fills the form; you click Submit
```

The [user guide](docs/GUIDE.md) covers every command and setting.

## What you need

- Python 3.11+ and, for job sites and form filling, Chrome (or Playwright's Chromium).
- A model: an Anthropic API key, or your own Claude subscription through the Claude Code CLI (personal use).
  Scoring a job costs one small call; tailoring one application, 3-8 calls.
- About 10 minutes for setup. Most of it is checking that the profile built from your resume is right, since
  it's the only source of facts JobPilot will use.

## Privacy

Everything is stored locally. Your resume, profile, tracker and applications live in your workspace
(`~/jobpilot` by default), outside the code, with a `.gitignore` that keeps them out of any repo. There's no
telemetry and no JobPilot server.

What does leave your machine:
- **Model calls.** Importing your resume, scoring jobs, tailoring and interview prep send your resume or profile
  text, with the job posting, to the model backend you configure: the Anthropic API with your key, or Anthropic
  through your Claude account (Claude Code). Their terms and your privacy settings with them apply. If you set
  `ANTHROPIC_BASE_URL`, calls go to that endpoint instead, and whoever runs it receives the text. `jobpilot doctor`
  shows the destination.
- **Nothing goes to the model until you agree.** JobPilot refuses model calls until you run
  `jobpilot setup --allow-model-calls` (or tell your agent yes when it asks); `--no-model-calls` turns it off.
- **Resume import asks first.** `jobpilot profile-import` names the destination and sends nothing until you agree
  (or pass `--yes`). To avoid sending the resume for import, write `data/profile.yaml` yourself, or have your AI
  agent write it.
- **Applications.** Job sites receive what their application forms ask for, only after you approve each one.

## Responsible use

JobPilot is for one person's job search, at a person's pace.
- Follow the terms of every site you use. LinkedIn and Indeed restrict automation: JobPilot reads them
  read-only in a visible browser and never applies through them; keep `--max-jobs` small or use `add-url`.
- Don't mass-apply. The approval gate exists so every application is one you'd stand behind.
- Review everything before you approve it. The fact check is strong, not infallible.
- Scores and rankings are opinions, not career advice.

## Project layout

```
skills/jobpilot/        the agent skill: SKILL.md, onboarding and command references
.claude-plugin/         Claude Code plugin + marketplace manifests  (.codex-plugin/ for Codex)
jobpilot/               the CLI: sources, matching, tailoring, ATS score, approval gate, dashboard
docs/GUIDE.md           the full user guide
tests/                  270+ tests, including real Chrome against local fixture pages
```

## Contributing

Bug reports, new job-site readers and better ATS heuristics are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).
Contributions that help evade bot detection, auto-submit without approval, or scrape sites that prohibit it
won't be accepted.

## Related

- [technical-learning-lab](https://github.com/mtibebu/technical-learning-lab): the companion study and
  interview-prep system (mock interviews, story banks, spaced review) for Claude Code. `jobpilot prep-kit`
  writes each role's prep kit into it, so its mock interviews use your real stories and gaps.
- [career-ops](https://github.com/career-ops-hq/career-ops): another open-source AI job search agent, which
  inspired the plugin packaging here.

## License

MIT. See [LICENSE](LICENSE).

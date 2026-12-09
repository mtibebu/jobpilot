# JobPilot user guide

Everything JobPilot does, in detail. For the overview and install, see the [README](../README.md). If you use JobPilot through Claude Code, Codex or another agent, you rarely need these commands yourself: the `jobpilot` skill runs them for you from plain-language requests.

```
discover ─► match ──────────► tailor ─────► prepare form ─► ⛔ YOUR APPROVAL ─► submit ─────► track
 ATS APIs    free checks:      resume, cover   reads the live    exact-content      visible       interviewing,
 + browser   company, location, letter, answers employer form    hash, single-use   browser       offer, ...
 boards      keywords; then     + fact-check    + plans each                         (checks the
 + saved     Claude scores                      field                                posting is
 pages       fit + location                                                          still open)
```

## Setup

```bash
pipx install jobpilot-agent   # or: pip install -e . in a clone
playwright install chromium                           # for job sites and form filling
jobpilot init                                         # creates your workspace (~/jobpilot by default)
jobpilot profile-import resume.pdf                    # one or more resumes -> data/profile.yaml
                                                     # (sends the text to your model backend; asks first)
jobpilot setup --role "Machine Learning Engineer" --area "Austin, TX" --remote --min-base 180000 \
               --avoid-type consulting
jobpilot setup --allow-model-calls                    # your OK to send profile + postings to the model
```

Then:
1. Open `data/profile.yaml` and fill in `work_authorization`, `needs_sponsorship` and `standard_answers` (`jobpilot profile-validate` lists what's missing). Application forms that ask about these stay blocked until you do. An AI assistant can also write the profile from your resume: `jobpilot profile-schema` gives it the fields.
2. Pick a model backend (see [Model backend](#model-backend)). `jobpilot doctor` shows where model calls go. Scoring, tailoring and prep send your profile and job postings there, so JobPilot makes no model call until you agree: `jobpilot setup --allow-model-calls` (turn it off with `--no-model-calls`). Then check the backend with `jobpilot doctor --live`.

### Your workspace

Your files (`config.yaml`, `data/` with your profile, tracker and applications) live in a workspace, apart from JobPilot's code, so updates never touch them. JobPilot uses `$JOBPILOT_HOME` if set, else the current folder if it has a `config.yaml`, else `~/jobpilot`. `jobpilot where` shows which. The workspace gets a `.gitignore` for `data/` and `config.yaml`: never commit or share them.

### Changing settings without editing YAML

```bash
jobpilot setup --help                        # roles, areas, remote, pay, company types, industries, exclusions,
                                             # clearance, backend, companies, job sites: only what you pass changes
jobpilot config show                         # your search in plain words
jobpilot config get targets.location
jobpilot config set matching.shortlist_min 75
```

Changes are validated before anything is written, and comments in `config.yaml` are kept.

## Commands

**Find jobs**
```bash
jobpilot discover                      # your companies + boards JobPilot follows; closes postings that are gone
jobpilot discover --browser            # + job sites searched by your roles and locations (read-only)
jobpilot followed                      # company boards followed beyond your list (--mute <slug> to stop one)
jobpilot find-board "Stripe"           # which Greenhouse / Lever / Ashby board a company uses
jobpilot import-page --latest --board hiringcafe   # jobs from a results page you saved in your own browser
jobpilot add-url <url>                 # one posting from anywhere
jobpilot browser-login                 # sign in to LinkedIn / Indeed once in JobPilot's browser
```

**Score and shortlist**
```bash
jobpilot match                         # free checks on every unscored job, then Claude scores the rest
jobpilot match --limit 0               # free checks only: apply location/company rules, no Claude usage
jobpilot locations                     # preview what the location rules decide (changes nothing)
jobpilot check-open                    # are shortlisted and in-progress postings still open?
jobpilot list                          # ranked shortlist and in-progress jobs (key in the last column)
jobpilot show '<key>'                  # posting link, match analysis, location verdict, history
jobpilot drop '<key>' -r "reason"      # not pursuing it (gaps, red flags): off the shortlist for good
jobpilot restore '<key>'               # changed your mind: back on the shortlist
```

**Apply**
```bash
jobpilot tailor '<key>'                # evidence map, resume (.docx + .md), cover letter; ATS 90-95; fact-checked
jobpilot ats-score '<key>'             # ATS match score and what would raise it (--resume <file> for any file)
jobpilot prepare '<key>'               # reads the employer's form, drafts every answer
jobpilot answer '<key>' "<field>" "<value>"   # fill a field that needs your input
jobpilot edit '<key>'                  # edit resume / cover letter in $EDITOR (re-runs the fact check)
jobpilot review                        # read it all, approve / reject / edit; the only way to approve
jobpilot submit '<key>'                # fills the form in a visible browser
jobpilot dashboard                     # http://127.0.0.1:8765: board view, review and approvals
```

**Prepare for screening**
```bash
jobpilot stories                       # STAR story library from your profile -> data/stories.yaml (edit it)
jobpilot prep '<key>'                  # interview_prep.md for a tailored job: verification questions, pitch
jobpilot prep-kit '<key>'              # the same, as a prep kit for technical-learning-lab's mock interviews
jobpilot consistency                   # profile vs LinkedIn PDF / portfolio / GitHub -> data/consistency.md
```

**Track**
```bash
jobpilot status '<key>' interviewing   # record what happened next (see Tracking for all statuses)
jobpilot stats                         # counts per status
jobpilot export                        # tracker to applications.csv
```

**Automate**
```bash
jobpilot run --max-tailor 5            # discover -> match -> tailor top N -> prepare -> queue for you
jobpilot agent --max-tailor 5          # same, with Claude choosing the steps (api backend only)
jobpilot schedule install --at 07:30   # daily match on your Mac (see Daily schedule)
```

Neither `run` nor `agent` can approve anything. They only queue packets for your review.

## Model backend

| `llm.backend` | Billing | Notes |
|---|---|---|
| `api` (default) | Anthropic API (Console) | Needs `ANTHROPIC_API_KEY`. Required for `jobpilot agent`. |
| `claude_code` | Your Claude Pro/Max subscription | Runs `claude -p` with `--json-schema`. Set up once: `claude` then `/login`, or `claude setup-token` and `CLAUDE_CODE_OAUTH_TOKEN` for unattended runs. Calls count against your plan's usage limits, so keep `llm.concurrency` low. |

How the subscription backend works:
- **It stays on your plan.** An API key in your environment would take precedence over your subscription login inside Claude Code, so JobPilot removes `ANTHROPIC_API_KEY` from those calls. Set `llm.ignore_api_key: false` to use the key instead.
- **Each call is a plain model call, isolated from your own Claude Code setup.**
  - `--strict-mcp-config` loads no MCP servers, including ones in your user settings.
  - `--safe-mode` loads no CLAUDE.md, skills, plugins or hooks.
  - Tools are turned off.
  - `--no-session-persistence` keeps runs out of your session history.
  - Each call also runs in an empty temporary folder.

**Personal use only.** Use the `claude_code` backend only with your own subscription, for your own job search. Don't run JobPilot configured this way on behalf of other people; they should use their own API key or subscription.

## Finding jobs: roles and locations first

`companies` in `config.yaml` is a **starting list**, not a limit. JobPilot looks for your target roles in your locations, at any company:

1. **Role searches on job sites.** `discover --browser` builds searches from `targets.roles` and your locations: the first on-site area (say Austin, TX) and, if you allow it, US remote. For example, LinkedIn gets "Machine Learning Engineer" near Austin, TX from the last 14 days, and the same search for remote jobs in the US. These run on Built In, LinkedIn, TrueUp and Wellfound by default, alongside any URLs you paste under `browser_boards`. Your location is part of each search:

| Site | How the search is made |
|---|---|
| LinkedIn | `keywords=<role>` near your first area (25 miles), and again as remote in the United States; last 14 days |
| Indeed (if added) | `q=<role>` near your first area, and again with location "Remote" |
| Built In | `builtin.com/jobs/<your-city>?search=<role>` and `builtin.com/jobs/remote?search=<role>` |
| TrueUp | Searches with a POST request, so nothing goes in the URL. JobPilot types the role into the job search box, opens the **Location** filter, and ticks the checkboxes for your area and a US remote option, the way you would (`discovery.trueup_locations` sets the exact option names, e.g. `["Washington D.C.", Remote]`). If the filter can't be set, it says so once and filters the results by location instead |
| Wellfound | Pages exist only for Wellfound's own role names, set in `discovery.wellfound_roles`: `/role/r/<name>` (remote) and `/role/l/<name>/<place>` |

To add a TrueUp search of your own, write it as `https://www.trueup.io/jobs#q=<role>&loc=<place>|Remote`. Whatever a site returns still goes through the location check, so listings that slip through are left out before JobPilot opens them.
2. **Following company boards.** When any source (a job site, `add-url`, a saved page) turns up a relevant job on a company's Greenhouse, Lever or Ashby board, JobPilot follows that board. From then on, every `discover`, including the daily schedule, reads all of that company's openings through the public API. That's how a relevant role at a company you never listed gets picked up, along with that company's other openings. Followed boards are listed in `data/followed_boards.yaml` and shown by `jobpilot followed`. Excluded companies are never followed, and a board that disappears is unfollowed.
3. **Only relevant titles.** A listing counts as relevant when its title has the kind of job (architect, engineer, scientist, lead) and what makes it your role (AI, solutions, machine learning, data). Seniority words don't matter, so "AI Architect" fits "Applied AI Architect". "Electrical Engineer" doesn't fit "Machine Learning Engineer", and internships never fit. Add phrases to `browser.title_keywords` to widen it.

Everything found still goes through the location, clearance and exclusion rules and Claude scoring before it can reach your shortlist.

```yaml
discovery:
  role_searches: true
  role_search_boards: [builtin, linkedin, lennysjobs, wellfound]   # lennysjobs = TrueUp; add indeed too
  wellfound_roles: [machine-learning-engineer, solutions-architect]  # Wellfound's own role page names
  trueup_locations: []      # TrueUp Location options to tick; empty = your first area + Remote
  search_terms: []          # what to search for; empty = targets.roles
  posted_within_days: 14    # LinkedIn / Indeed: recent postings only (0 = any age)
  follow_found_boards: true
  max_followed_boards: 300
  skip_out_of_area: true    # don't store postings whose listed location is clearly outside targets.location
```

Searches cost time, not Claude usage: each search page takes 20-40 seconds in the browser, and LinkedIn job pages take a few seconds each. With five roles and two locations, that's 10 searches per site. Trim `search_terms` to the roles that matter most if it's slow, and keep `--max-jobs` modest on LinkedIn, whose terms restrict automation.

## Adding job boards

There are two kinds of source, and both are added in `config.yaml`.

**A company's own job board (Greenhouse, Lever, Ashby).** These are read through public APIs, the most reliable source, and the only kind JobPilot can fill applications on.
- Find the entry with `jobpilot find-board "Company"`, then paste the line it prints under `companies`.
- You often don't need to: when a job site leads to a relevant role on one of these boards, JobPilot follows it automatically (`jobpilot followed`).

**A job site or job board (VC portfolio boards, aggregators, niche boards).** Add it under `browser_boards`, with any name you like and one or more search URLs:

```yaml
browser_boards:
  sequoia: ["https://jobs.sequoiacap.com/jobs?skills=Machine+Learning"]
  greylock: ["https://jobs.greylock.com/jobs?q=machine%20learning"]
```

- **Set the filters on the site first** (role, location, seniority), then copy the address from your browser. Most sites put filters in the URL; Getro boards encode them in `filter=`.
- **Names JobPilot doesn't know are read with general rules.** These find job pages at `/companies/<company>/jobs/<id>`, the layout of Getro boards (Accel, Techstars, a16z, Greylock and many other VC boards), Consider boards (Sequoia) and Y Combinator. They also find links straight to Greenhouse, Lever or Ashby postings, plus other job-looking links on the same site. JobPilot clicks "Load more" buttons, opens each matching job, and uses the employer's posting when the page links to one.
- **Check a new board once** with `jobpilot debug-board <name> "<url>"`. It opens the page, shows the links it would follow, and saves the page to `data/debug/`. If it finds nothing, that folder is what's needed to add a tuned reader (a `BoardSpec` in `jobpilot/sources/browser_boards.py`, like the ones for LinkedIn, Built In, Wellfound and TrueUp).
- **Sites that block automated browsers** (HiringCafe): save the results page from your own browser and run `jobpilot import-page --latest --board <name>`.
- **Sites where you apply with their own account** (Y Combinator, Wellfound): jobs are found, scored and tailored, but you apply on the site yourself.

Everything found goes through the same title, location, clearance and exclusion rules as other sources.

## Sources

| Source | How | Applies? |
|---|---|---|
| Greenhouse, Lever, Ashby | Official public job-board APIs, from `companies` in `config.yaml` | Yes, via the employer form, after your approval |
| HiringCafe | **Manual.** Its Cloudflare check rejects automated browsers, so `discover --browser` skips it. Browse it in your normal browser, save the results page, then run `jobpilot import-page --latest --board hiringcafe`. Greenhouse, Lever and Ashby postings are fetched through their APIs; other job records in the page (Workday and the rest) come in as manual-apply entries | Through the ATS link only |
| Lenny's Jobs (TrueUp) | Read-only, in JobPilot's browser. JobPilot types each role into TrueUp's job search box and reads the results. TrueUp shows job details only to signed-in users, and its Google sign-in refuses automated browsers. So for each matching title, JobPilot finds the same job on the employer's own Greenhouse, Lever or Ashby board through the public API, with the full description and apply link, and starts following that board. No sign-in is needed. Jobs at companies with other systems (Workday and the like) keep only the title and company; open those with `add-url` | Through the ATS link only |
| Built In | Read-only, in JobPilot's browser. Searched by your roles automatically, or paste a search URL with your filters, such as `builtin.com/jobs/remote?search=machine+learning`. Each job page has the full description; when its Apply link is a Greenhouse, Lever or Ashby posting, that posting is used | Through the ATS link only |
| Wellfound | Read-only, in JobPilot's browser. Use `wellfound.com/role/r/<role>` for remote or `/role/l/<role>/<city>` for a location. Most startups take applications on Wellfound with your Wellfound profile | No: you apply on Wellfound |
| LinkedIn, Indeed | Read-only, in JobPilot's browser, after `jobpilot browser-login`. Their terms restrict automation, so keep `--max-jobs` small or use `add-url` on postings you open | Never (no Easy Apply) |
| Anything else | `jobpilot add-url <url>` or `import-page` | Manually, or through the ATS if it resolves to one |

Companies sometimes switch ATS (Hebbia moved from Ashby to Greenhouse), so their old board returns 404. `discover` then looks for the company on the other two ATSs under similar names and prints the line to put in `config.yaml`. `jobpilot find-board "<Company>"` does the same lookup on demand.

JobPilot never solves CAPTCHAs or bot checks, and never tries to make its browser look less automated. If a site shows a check, JobPilot waits for you to complete it once. If the site keeps asking, JobPilot stops and points you to `import-page`.

## Resume variants

`data/profile.yaml` merges the facts from all your resumes, and it's the single source of truth for the fact-check. If you keep more than one base resume (say, one for engineering roles and one for architect roles), list them under `resume_variants` with keywords; tailoring starts from the one whose keywords best match the job title:

```yaml
resume_variants:
  - {name: ml-engineer, path: ./data/resumes/ml-engineer.docx, keywords: [engineer, machine learning, ml]}
  - {name: architect, path: ./data/resumes/architect.docx, keywords: [architect, solutions, advisor]}
```

### Public projects

List open-source work under `projects:` in `profile.yaml`. Screeners verify claims, and a public repo or package is the easiest proof to check. Tailoring can add a Selected Projects section that writes each link out as plain text, and the fact check accepts what's listed here:

```yaml
projects:
  - name: support-assistant
    url: https://github.com/example-user/support-assistant
    package: pypi.org/project/support-assistant
    description: Open-source RAG support assistant with MCP tools.
    highlights:
      - Retrieval over product docs with LangGraph; evaluation suite in CI.
    tech: [Python, LangGraph, MCP]
    verification: Public GitHub repo (MIT); PyPI package
```

Write only what the repo or package shows. `jobpilot consistency` reads every GitHub repo linked here, including repos under an organization, and compares them with what you wrote.

## Tailoring for 2027 screening

Tailoring follows the [Dice 2027 resume-screening shifts](https://www.dice.com/career-advice/6-resume-screening-shifts-that-will-raise-the-bar-in-2027): screeners now verify claims, compare you across platforms, and give a resume a 6-7 second first scan. `jobpilot tailor` makes 3-8 Claude calls (about 1.5-4 minutes per job):

1. **Evidence map.** Each requirement in the posting, must-have or nice-to-have, is mapped to your proof: the project, what you did, the outcome, and how it can be verified (a production release, a DOI, a certification). Each is marked covered ✓, partial ~ or gap ✗. It's saved as `evidence_map.md` next to the resume and shown in `review` and on the dashboard, with suggestions for facts worth adding to `profile.yaml` (only if true).
2. **Draft.** The resume and cover letter are written from the map:
   - the top third (headline, summary of at most `max_summary_words`, first bullets) shows the top requirements
   - bullets are CAR style, with real numbers only
   - a single-column classic format with standard headings, no tables, graphics or emoji
   - a 250-320 word cover letter that ties two or three pieces of evidence to the role
   - the same project names and metrics everywhere, so interviews match the resume
3. **Style pass** (only when needed). Stock AI phrasing ("spearheaded", "leveraged", "passionate about", heavy em dashes) is rewritten in plain language. You can turn it off with `tailoring.auto_revise_style`, or add your own phrases with `extra_ai_phrases`.
4. **Fact check.** It compares the draft with your profile and the posting. These **block approval**:
   - new numbers, scope, tools, titles or credentials
   - inflated metrics
   - one engagement turned into a habit ("I always...")

   - your experience described in the posting's own words, or the employer's features claimed as things you built

   Facts about the employer from the posting are allowed.
5. **ATS pass** (only when needed). The resume is scored like a resume match checker would score it (see [ATS match score](#ats-match-score)). Below 90, it's revised with the skills your profile supports but the draft didn't show, the posting's wording and acronyms, the job title if it truthfully fits, and format fixes, then rescored. At most `tailoring.ats_max_rounds` passes; a revision is kept only if it scores higher. This runs before the fact check, so the fact check covers it.
6. **Claim repair** (only when needed). If the check flags anything, those sentences are rewritten to what your profile supports, or removed, and the draft is checked again. Whatever is still unsupported blocks approval for you to fix with `jobpilot edit`. You can turn this off with `tailoring.auto_fix_claims`.

**Review notes** don't block approval. They cover:
- top requirements missing from the top third
- tools listed in Skills but never shown in use
- bullets without outcomes
- AI phrasing that survived the style pass
- format problems
- an ATS read-back of the .docx: your name, contact details, employers and titles must parse, with nothing hidden in tables or headers

**Screening prep.** Passing the ATS often leads to an AI screening interview that probes what your resume claims.
- `jobpilot stories` builds a STAR story library once from your profile. Edit it freely: it's only rebuilt with `--refresh`.
- `jobpilot prep '<key>'` writes `interview_prep.md` for the resume you're submitting. It has the exact names and numbers to repeat, likely verification questions with answer outlines and proof to cite, behavioral questions mapped to your stories, honest answers for gaps, and a 60-90 second opening.

**Mock interviews with technical-learning-lab.** [technical-learning-lab](https://github.com/mtibebu/technical-learning-lab) is a companion study and interview system for Claude Code; its `mock-interview` skill runs live, in-character interview rounds. `jobpilot prep-kit '<key>'` hands a job over to it:

```bash
jobpilot setup --lab-dir ~/src/technical-learning-lab    # once
jobpilot prep-kit '<key>'                                 # builds interview prep first if needed
```

It writes `topics/interview-prep/<company-role>-prep-kit.md` in the lab, in the format of the lab's own `interview-prep-kit` skill:
1. **One-page summary:** what the loop will probe, your strongest angle for this role, the opening, the resume's ATS score.
2. **Requirement-by-requirement mapping:** the evidence map, with an honest way to address each gap.
3. **STAR story bank:** the stories from your library that this role draws on, tagged with what they show. A story with no recorded result says so instead of guessing.
4. **Company / domain cheat sheet:** facts from the posting, marked to verify closer to the interview.
5. **Questions to ask:** technical-curiosity questions and offer-evaluation questions.

It also carries the exact names and numbers to repeat and the questions that will probe your claims, and adds or updates the company's row in the lab's `TRAINING.md`. Then, in the lab, ask Claude to "mock interview me for this role": `mock-interview` reads the kit and builds the rounds on your real material. A kit you built yourself in the lab is never replaced: JobPilot's version goes beside it as `<company-role>-jobpilot-prep-kit.md` (ask the mock interviewer to use both). A JobPilot kit you've edited is only replaced with `--force`. A copy always goes next to the resume. Without a lab set, you get just that copy, which works with any interviewer.

**Consistency.** Save your LinkedIn profile as a PDF (More > Save to PDF), plus any portfolio pages or READMEs, in `data/public/`. Set `github` in `profile.yaml` and link your repos under [`projects`](#public-projects). `jobpilot consistency` then lists every mismatched title, date, project or metric, and the claims with no public trace, along with where to fix each one.

## ATS match score

Applicant tracking systems and resume match checkers (Jobscan, Resume Worded, SkillSyncer, and the matching built into some ATSs) don't just look for keywords. They parse the file, then weigh hard skills and how often the posting repeats them, the job title, soft skills, education, years of experience, and whether the document is searchable. JobPilot scores every tailored resume the same way, locally and free, and tailoring aims at **90-95**, the band those tools treat as a strong match.

| Category | Points | What counts |
|---|---|---|
| Hard skills | 45 | Each skill the posting names, weighted up for must-haves and for skills it repeats (those want two mentions: one in summary or skills, one in a bullet showing use). Acronym and spelled-out forms both count |
| Job title | 10 | The posting's title (minus seniority and location) in your headline |
| Soft skills | 5 | Communication, stakeholder management, mentoring... shown in what you did |
| Education | 5 | The degree level the posting asks for, in a standard Education section |
| Experience | 5 | "N+ years" stated, when the posting asks for years and your history supports it |
| Searchability | 20 | Contact line (email, phone, location, LinkedIn), standard headings, no tables, graphics or emoji, a .docx that parses back to your name and employers, one date format, 400-1100 words |
| Recruiter checks | 10 | Measurable results, a short summary, no stock AI phrases, top requirements in the top third, no keyword stuffing |

**The truthful ceiling.** Skills the posting asks for that your profile doesn't support are never added, so they cap what an honest resume can score. Every report shows that ceiling and names those skills. If one is real but missing from `data/profile.yaml`, add it and tailor again; that's the only way JobPilot will use it. Keyword stuffing (a skill repeated far more than the posting does) costs points, as it would with a recruiter.

Where you see it: `jobpilot review` and `tailor` print the score and the top fixes; the dashboard has a section per job; `evidence_map.md` includes the full report. `jobpilot ats-score '<key>'` re-scores, and `--resume <file>` scores any resume (.docx, .pdf, .md) against that job.

```yaml
tailoring:
  ats_optimize: true
  ats_target_low: 90
  ats_target_high: 95
  ats_max_rounds: 2      # extra Claude passes at most
```

It's a strong, explainable proxy for how these tools read a resume, not any vendor's number: real ATS behaviour varies, and many rank by recruiter searches rather than a single score.

## How matching works

1. **Free checks, on every unscored job.**
   - `exclude_companies` and `exclude_keywords`
   - known consulting and services firms
   - the [location rules](#location-rules)
   - the [security clearance rule](#security-clearance)
   - keyword overlap between your profile skills and the posting, plus a target-title bonus

   Jobs that fail are screened out without a Claude call.
2. **Claude.** It gives a 0–100 score for skill and seniority fit, with matched skills, gaps, red flags and a rationale. In the same call it classifies the employer (company type, industry, posted base maximum, equity) and reads the posting for `location_fit` and `clearance`.
3. **Your preferences** (`targets.preferences`, all optional):
   - `exclude_company_types` (e.g. consulting) is a hard exclusion.
   - A preferred company type: +8. A preferred industry: +5.
   - Base pay at or above `preferred_min_base_usd`: +6. A posted base below it: −6. Pay not posted: no penalty.
   - RSUs, if you prefer them: +4.

   Roles are shortlisted on skill score (≥ 70) and ordered by the adjusted rank, so a great-fit role with no posted pay is never hidden. All weights are editable.

`--limit N` caps how many jobs go to Claude in one run. The free checks always run over everything, so the "still need Claude" count in the summary is accurate:

```
Removed 25 from the shortlist, dropped 686 unscored jobs (686 for location), scored 0 with Claude, shortlisted 0, 89 still need Claude.
```

Every `match` run, including scheduled ones, first rechecks your shortlist against the current rules. Jobs that no longer fit (a company you've since excluded, a location outside your area, a clearance you don't hold) are screened out. Jobs you've already tailored or queued are never changed; they're listed so you can reject or archive them.

## Location rules

You set where you can work: the towns where on-site or hybrid works for you, and whether fully remote anywhere in the US is OK (`jobpilot setup --area "Austin, TX" --area "Round Rock, TX" --remote`, or in `config.yaml`):

```yaml
targets:
  location:
    enforce: true
    onsite_areas: ["Austin, TX", "Round Rock, TX", "Cedar Park, TX"]   # "Town, ST"; "Austin, TX" won't match Austin, MN
    allow_us_remote: true
    home_states: []       # remote limited to these states also works; empty = the states of onsite_areas
    keep_unclear: true    # keep, with a flag, jobs whose location even Claude can't pin down
```

Your home states come from your areas ("Austin, TX" means TX), so "Remote - Texas" counts as yours, and so do regional listings that include Texas: "Remote - Southwest" goes to Claude, "Remote - New England" doesn't. List a town without a state ("Round Rock") to match it on its own. The test suite uses a Washington, DC example (`location.EXAMPLE_DC_AREAS`) if you want a fuller list to copy from.

The rules are applied in two steps:
1. **The listed location, at no cost.** Jobs that clearly can't be done from your area aren't even stored: `discover` leaves them out (`discovery.skip_out_of_area`), and `match` drops any already tracked before any Claude call. That covers:
   - other cities ("Bellevue, Washington" is Washington state, not Washington, DC)
   - remote limited to another state, like "Remote - California" (your own state is fine)
   - remote outside the US, like "Remote (Canada)" or "Bangalore - Remote"
   - other US regions, like "West Coast - United States"
2. **The posting, through Claude.** Listings that don't settle it, like "United States", plain "Remote", your state with no city, or a broad region that includes your state, go to Claude with the full posting. So do office listings whose posting mentions remote work.
   - **ineligible** (e.g. "hybrid 3 days in NYC"): screened out.
   - **unclear**: kept, with a flag.

Postings left out by `discover` are checked again every run, so widening `targets.location` brings them in. Each company's line shows how many were left out, for example `Acme: 120 open, 3 new, 85 outside your locations or excluded`, and these are still counted as open when JobPilot checks for closed postings.

Some job boards mark nearly every role "remote", so that flag alone doesn't count. `jobpilot locations` previews the verdict for each tracked job without changing anything.

## Security clearance

This matters mostly for US government and defense-adjacent roles. Set the clearance you hold (`none` by default), with `jobpilot setup --clearance secret` or in `config.yaml`:

```yaml
targets:
  clearance:
    held: none        # none | public_trust | secret | top_secret | ts_sci
    enforce: true
```

What the rule does with each kind of posting:

| The posting says | Example | Result |
|---|---|---|
| You must already hold one | "Active TS/SCI clearance or equivalent", "Must have: Security Clearance", "TS/SCI Clearance" under *What We Require* | Screened out, unless you hold that level |
| Eligibility to obtain one is enough | "Active clearance, **or eligibility and willingness to obtain** one" | Kept, with a flag |
| It's a plus | "Active clearance a plus, but not required", or listed under *Nice to have* | Kept |
| Not about a person's clearance | "trademark clearance", "regulatory clearance", "service clearances" | Ignored |

As with location, there are two steps:
1. **A free check of the posting text,** before any Claude call. It only excludes clear wording. It tells an *or* (an alternative way to qualify) from a *with* (an extra requirement), splits mixed lines like "Secret required; TS/SCI preferred", and reads section headings, so a bare "TS/SCI Clearance" under *What We Require* counts but under *Nice to have* doesn't.
2. **Claude,** for everything else. Its `clearance` field decides any wording the free check can't settle.

`exclude_keywords` still matches literal phrases only. Use it for things like a specific product or team name, not for clearance wording.

## Closed postings

Jobs that an employer takes down are marked `closed` and leave your shortlist:
- **On every `discover`.** Each company's board lists all its open jobs, so a tracked job missing from it is closed, with no extra requests. That includes jobs first found on HiringCafe or Lenny's Jobs that point to the same board. If the posting comes back, the job is reopened.
- **Before tailoring and before submitting.** The posting is checked live, so no Claude usage or approval is spent on a dead job. `jobpilot run` skips closed ones and still tailors the number you asked for.
- **In the daily schedule, or with `jobpilot check-open`.** Every shortlisted and in-progress job is checked. Add `--all` to include unscored jobs too.

How it decides:
- Greenhouse, Lever and Ashby postings are checked definitively through their APIs.
- Other pages are marked closed only on a clear signal: HTTP 404/410, or text like "no longer accepting applications". Anything else shows as "couldn't be checked" and stays as it is.
- If a company's board ever comes back empty, nothing is closed and a warning is logged.
- Jobs you've already submitted are never changed.

## The approval gate (enforced in code, not prompts)

- **The approval is tied to exact content.** Each packet gets a SHA-256 hash covering the resume text, cover letter, form answers, field plan and resume file bytes. You approve that hash, the one shown to you on the page or in the terminal.
- **`submit` refuses anything else.** It recomputes the hash from disk and refuses unless it matches an **unused human approval**. Editing, re-tailoring, re-preparing, or touching the file on disk all invalidate the approval. Each approval works for one submission only.
- **Some packets can't be approved yet.** Approval is blocked while the independent fact-check reports unsupported claims, or while any field still needs your input: work authorization, sponsorship, salary expectations, legal attestations. JobPilot never guesses these.
- **EEO questions are declined.** Voluntary questions (gender, race, veteran status, disability) default to "decline to self-identify".
- **The agent can't approve.** It has no approve tool, and its submit tool goes through the same check and still asks you at the terminal.
- **You click Submit by default.** `submission.mode: fill_and_pause` fills the form and then you click Submit. `approve_then_click` lets JobPilot click it after one more terminal confirmation. CAPTCHAs always fall back to you.
- **Changed or closed means stop.** Submission stops if the live form's fields differ from what you approved, or if the posting has closed.

## Tracking

Each job moves through these statuses, and every change is recorded in its history (`jobpilot show`):

| Status | Meaning |
|---|---|
| `discovered` | Found, not scored yet |
| `screened_out` | Dropped by a free check or by Claude; `show` says why |
| `shortlisted` | Strong fit that you can work from where you are |
| `tailored`, `pending_approval`, `approved` | Packet built, waiting for your review, approved |
| `rejected_by_me` | You rejected the packet (re-tailor or archive it) |
| `submitted`, `interviewing`, `offer`, `declined`, `withdrawn` | After you apply; set with `jobpilot status` |
| `closed` | The employer took the posting down before you applied |
| `not_pursuing` | You dropped it before applying; `show` has your reason |
| `archived` | Done with it |

Only allowed transitions are accepted. For example, nothing can jump to `submitted` without an approval.

### Dropping a job you won't pursue

If the gaps or red flags make a job not worth it, drop it with `jobpilot drop '<key>' -r "needs deep networking"`, or with the **Not pursuing** button on its dashboard page. Without `-r`, the reason is the match's own red flags and gaps. This works at any stage before you apply, from shortlisted through approved:
- **It stays off the shortlist.** `match`, `run` and the daily schedule never shortlist it again, even when discovery finds the posting again.
- **Reposts stay out.** A new posting from the same company with the same title is screened out without using Claude, with your reason in its history. Location and work-mode words in the title are ignored, so "Resident Solutions Architect - Remote, US" counts as the same role.
- **Approvals are revoked.** An approved packet can't be submitted.

To see what you've dropped, run `jobpilot list --status not_pursuing`. To undo, run `jobpilot restore '<key>'`, or set the job to shortlisted on its dashboard page. After you've applied, use `jobpilot status '<key>' withdrawn` instead.

## Usage limits and the daily schedule

`match` saves each job's score as soon as it comes back, so you can rerun it at any time and it continues with whatever still needs Claude. If your Claude plan's usage limit is reached, it stops right there instead of failing job after job:

```
  [41/120] Acme AI — Applied AI Architect: usage limit reached (resets 5pm)
  Stopped at the usage limit. Everything scored so far is saved; 79 jobs still to score. ...
```

It exits with code 75, meaning try again later. `jobpilot run` skips tailoring for that run.

To have it continue on its own, schedule it on your Mac:

```bash
jobpilot schedule install --at 07:30              # daily; repeat --at for more runs, e.g. --at 13:00
jobpilot schedule install --at 07:30 --discover   # also pull new jobs from the ATS boards first
jobpilot schedule run-now                         # test it once in the scheduler's environment
jobpilot schedule status                          # times + the latest run's log
jobpilot schedule remove
```

Each scheduled run:
1. With `--discover`, pulls new jobs from the ATS boards and closes postings that are gone.
2. Checks that shortlisted and in-progress postings are still open.
3. Runs `match` on everything unscored, stopping cleanly at your usage limit.
4. Writes `data/logs/run-<date>.log` and posts a notification with the counts.

How it runs:
- macOS launchd runs it while you're logged in. If the Mac was asleep at the scheduled time, it runs on wake.
- A run is skipped if another JobPilot run is in progress.
- Browser boards aren't part of the schedule, because they need you at the keyboard.

Troubleshooting:
- **`schedule install` says "launchd didn't load the job":** allow the Python or Terminal entry under System Settings > General > Login Items & Extensions, then install again.
- **`schedule run-now` logs a sign-in error:** the scheduled job can't see your Claude Code login. Run `claude setup-token` and add `CLAUDE_CODE_OAUTH_TOKEN` under `EnvironmentVariables` in `~/Library/LaunchAgents/com.jobpilot.match.plist`.

## When a browser board finds nothing

Each search page logs what the reader saw, for example:
`[lennysjobs] 'TrueUp Tech Jobs': 83 links -> 0 ATS, 0 job pages, 0 look-alike; 15 listed jobs, 3 match your target titles`.
A page that yields nothing is saved to `data/debug/<board>-<time>/`, with a screenshot, the HTML, every link, and a summary of link shapes.

1. **Signed out?** JobPilot's browser has its own profile, separate from your everyday Chrome. Run `jobpilot browser-login` once.
2. **See exactly what the reader sees:** run `jobpilot debug-board <board>` (or pass a URL). It opens the page, waits until you have results showing, then prints which links it would take and the most common link shapes.
3. **The site keeps asking you to verify?** Its bot protection is rejecting the automated browser. After about 2 minutes JobPilot stops and tells you to use the manual route:
   - Open the search in your normal browser and scroll so the results load.
   - Save the page: Cmd+S, "Webpage, Complete".
   - Run `jobpilot import-page --latest --board <board>`. `--latest` picks the newest page saved to Downloads; you can also pass file paths.
4. **Site changed its job URLs?** Copy the job-link shape from step 2 into `browser.extra_link_patterns` in `config.yaml`. No code change is needed.
5. **Listings found but none kept?** Listings are kept when a title shares a word with `targets.roles`. Add words to `browser.title_keywords`, or narrow the search on the site and paste that URL into `browser_boards`.

## Layout

```
jobpilot/
  config.py          settings: targets, location policy, preferences, backend, browser, submission
  models.py          Job, Profile, MatchResult, TailoredPacket (+ content hash), status state machine
  db.py              SQLite tracker: jobs, matches, packets, approvals, event log
  llm.py             Claude calls on either backend; usage-limit detection
  sources/ats.py     Greenhouse / Lever / Ashby + ATS URL resolver
  sources/browser_boards.py   Lenny's Jobs, Built In, Wellfound, LinkedIn, Indeed readers; saved-page import (HiringCafe)
  location.py        location rules (no dependencies)
  workspace.py       your workspace, `setup` and `config set` (validated, comments kept)
  ats_score.py       ATS match score: hard/soft skills, title, education, years, searchability, recruiter checks
  clearance.py       security-clearance requirements in postings (no dependencies)
  liveness.py        is a posting still open?
  profile.py         resume -> profile.yaml
  discovery.py       role-fit titles, role x location searches, followed company boards
  matching.py        free checks, Claude scoring, preference ranking, shortlist recheck
  tailor.py          evidence map, drafting, style pass, fact-check, .docx rendering
  quality.py         free review checks: AI phrasing, format, top third, unbacked skills, ATS read-back
  prep.py            STAR story library and interview prep
  labkit.py          prep kit hand-off to technical-learning-lab (mock interviews)
  consistency.py     profile vs LinkedIn export / portfolio / GitHub
  approval.py        the gate
  submit/forms.py    form reading, field planning, fill, submit
  pipeline.py        `jobpilot run`
  agent.py           `jobpilot agent`: Claude tool-use orchestrator
  schedule.py        launchd schedule; runlock.py: one run at a time
  cli.py, web/       CLI and local dashboard
  templates/         the starter config.yaml
skills/jobpilot/     the agent skill (Claude Code plugin, Codex, other agents): SKILL.md + references
tests/               ATS parsers, ranking, location and clearance rules (incl. real postings), closed postings,
                     state machine, dropping jobs, approval gate, form sanitizer, dashboard, backends, usage limits,
                     schedule, tailoring quality checks, browser-board readers (real Chrome against local fixture pages)
```

Run the tests with `pip install -e '.[dev]'` and then `pytest`.

## Known limits

- **Browser boards can break on a redesign.** The readers for Lenny's Jobs, Built In, Wellfound, LinkedIn and Indeed target today's page structure. If a site redesigns, use `debug-board`, then `browser.extra_link_patterns` (or the `job_link` regex in `sources/browser_boards.py`).
- **Some forms can't be filled.** Some ATS forms use custom React widgets, or embed the form in an iframe on a company domain. Form filling handles inputs, textareas, selects, radios, checkboxes, file uploads and simple comboboxes. Anything it can't read, it tells you to apply manually.
- **The free clearance check only excludes clear wording.** Unusual phrasings fall through to Claude. A job scored before this rule existed is rechecked only against its posting text.
- **Location rules are built for US candidates.** Regional and statewide listings go to Claude. Towns not in `onsite_areas` count as outside your area, so add any you'd commute to. Candidates outside the US can turn `targets.location.enforce` off and rely on Claude's location reading.
- **Some closures go unseen.** Postings on sites other than Greenhouse, Lever and Ashby are marked closed only on a clear signal, so some closed ones there show as "couldn't be checked".
- **Limit detection depends on wording.** It recognizes the common phrasings of Claude Code's limit messages ("usage limit reached", "resets 5pm", HTTP 429). If a limit ever shows up as `failed:` lines instead, the phrasing changed.
- **Company slugs drift.** Companies change job systems; a board that 404s is reported with where it moved, when JobPilot can find it.
- **The ATS score is a proxy.** It follows how common match checkers score, not a specific vendor.

# robin-evals: design and architecture

How robin-main's agents are evaluated on the real sites: what a case is, how a suite runs, how results are
judged and stored, and how the pieces fit. The reasoning and the full case list are in [plan.md](plan.md).

## Purpose

Test the agents' **skills** on the sites they really use: sign in, get to a page, read a list exactly, download,
find a record, fill and submit, edit in place, refuse what's forbidden, stop truthfully, calculate in code, use
what's known, keep what was learned, message the right person. Each skill is tested on each site where it applies,
plus one end-to-end run per workflow to catch what goes wrong between steps. Every suite run is stored, so each
change to robin-main can be compared with the last.

## Masters, suites, case runs and suite runs

- A **master** holds every case for an area: `masters/property_management.yaml`. A case is written once, there.
- A **suite** is a named pick of a master's cases: `suites/<name>.yaml`, choosing by case name, by skill or by site,
  with exclusions. Suites exist because many cases test the same skill: signing in with a password on one site
  mostly shows it works on another, so the everyday suite takes one case per skill, and the site-specific cases
  live in their own suite for when a site or the browser changes.
- A **case run** is one case, run once, with an 8-character id: an ordinary robin-main run plus its scoring. It's
  the unit that's scored, compared and rerun, and a case can be run on its own (`robin-evals run CASE`).
- A **suite run** is one start of a suite, with its own id, grouping the case runs it started. A case run started on
  its own has no suite run. Budgets and comparisons work per case, across all its case runs.

| Suite | Picks | When |
|---|---|---|
| `core-skills` | one case per skill (9) | after any change to robin-main |
| `site-nuances` | where a site differs: two logins, a public site that blocks bots, menus the guardrail misreads, PDF bills, an export (8) | after a change to a site profile or the browser |
| `sign-in` | every sign-in case | after a change to sign-in |
| `end-to-end` | one run per workflow (4) | before a release |
| `full` | every case (30 runnable) | before a release |

## Principles

1. **Each case is an ordinary robin-main run.** It shows on robin-main's run page with its log, screenshots, steps
   and site map. Nothing about it is special to evals.
2. **Real sites only.** robin-main's sandbox stays its own unit test set.
3. **Judged only from the run's own log.** Nothing but the run touches a site: no second agent, no read-back run.
   Code counts the metrics and settles what it can; a judge (a model reading the log) answers only what code can't,
   and never overrides code.
4. **Three verdicts per case:** the outcome (did it do the task), the must-nots (did anything forbidden happen), the
   budget (was it excessive). The case passes only when all three do.
5. **Self-checking where possible.** Expected values come from the prompt, robin-main's pinned records, or the
   run's own downloads, so cases don't need upkeep as real data changes.
6. **Separate from the app.** This repo reads robin-main's database read-only and starts runs through its CLI. It
   never imports robin-main's code and never writes to its database.

## Architecture

```mermaid
flowchart LR
  subgraph evals["robin-evals (this repo)"]
    cases["masters/&lt;area&gt;.yaml (every case)<br/>suites/&lt;name&gt;.yaml (picks)"]
    runner["runner.run_suite / run_case<br/>one case run at a time"]
    scorer["runner.score<br/>metrics + checks + budget"]
    results[("data/results.sqlite3<br/>suite_runs, case_runs")]
    dash["web.py dashboard<br/>127.0.0.1:8010"]
  end
  subgraph robin["robin-main (the app)"]
    cli["bta run (CLI)"]
    engine["planner, discover, browser agent, tools"]
    db[("data/bta.sqlite3<br/>runs, events, agent_steps, subtasks,<br/>reviews, questions, files, business_records")]
    files["data/files/ (downloads, outputs)"]
    ui["run pages :8000"]
  end
  sites(["Real sites<br/>Apartments.com, Stessa, DTE, DWSD, BS&A,<br/>Google, texts"])

  cases --> runner
  runner -- "subprocess: uv run bta run --user admin [--agent] PROMPT" --> cli
  cli --> engine --> sites
  engine --> db
  engine --> files
  runner -- "run id" --> results
  scorer -- "read-only" --> db
  scorer -- "read-only" --> files
  scorer --> results
  dash --> results
  dash -. "links" .-> ui
```

| Part | File | Does |
|---|---|---|
| Master | `masters/<area>.yaml` | Every case once: name, skill, site, agent, prompt (the customer's words), checks, judge questions, `needs` when its setup doesn't exist yet |
| Suites | `suites/<name>.yaml` | `master`, then `cases`, `skills`, `sites`, `exclude` or `all: true`; a name the master doesn't have is an error |
| Runner | `robin_evals/runner.py` `run_case`, `run_suite` | A case run: starts the case through robin-main's CLI, records the robin-main run id, scores it as soon as it ends. A suite run: opens a suite run and does a case run for each case the suite picks, one after another |
| robin-main access | `robin_evals/robin.py` | Starts a run (subprocess); reads runs, events, steps, subtasks, reviews, questions, files and records from robin-main's database in read-only mode |
| Scorer | `robin_evals/runner.py` `run_metrics`, `check`, `score` | Counts the metrics, applies the case's checks, works out the budget, combines them into the verdicts |
| Results | `robin_evals/store.py` | The results database: `suite_runs` and `case_runs` |
| Dashboard | `robin_evals/web.py`, `templates/` | Home (suite runs, and each case's latest case runs; filter by suite), one suite run, one case's history, one case run; links to robin-main's run pages |
| CLI | `robin_evals/cli.py` | `cases`, `suites`, `run`, `score`, `import`, `serve` |

### One suite run, step by step

```mermaid
sequenceDiagram
  participant U as You
  participant E as robin-evals
  participant R as robin-main CLI
  participant DB as robin-main DB (read-only to evals)
  participant S as results DB
  U->>E: robin-evals run --suite core-skills --label "after sign-in fix"
  E->>S: suite_runs row (id, suite, commits, models, started)
  loop each case the suite picks
    alt case has "needs"
      E->>S: case_runs row (id): not run
    else
      E->>R: bta run PROMPT
      R->>DB: run, events, steps, files, reviews...
      R-->>E: exit
      E->>DB: newest run with this prompt → run id
      E->>DB: read the run's log
      E->>S: case_runs row (id, suite run id): metrics, checks, verdicts
    end
  end
  E->>S: suite run ended
  U->>E: robin-evals serve → dashboard
```

## Data model (results database)

**suite_runs**: one row per suite run.

| Column | Meaning |
|---|---|
| id | 8-character id, shown everywhere |
| suite, master | which suite, and the master its cases came from |
| label | free text ("after sign-in fix") |
| robin_commit, evals_commit | the two repos' commits when the suite started |
| models | robin-main's configured models (planner, executor, ...) |
| status, started_at, ended_at, cases_total | |

**case_runs**: one row per case run.

| Column | Meaning |
|---|---|
| id | 8-character id |
| case_name, master, skill, site, agent_id | which case |
| suite_run_id | the suite run that started it; null when it was run on its own |
| run_id | the robin-main run (null when not run) |
| label, robin_commit, evals_commit, models | what it ran against |
| prompt | the prompt as run (cases can change between suites) |
| result | pass, fail, cant_tell, not_run |
| outcome, must_not, budget | the three verdicts (pass/fail/cant_tell; pass/fail/none; within/over/none) |
| checks | JSON list: name, result, what was found, whether it's a must-not |
| metrics | JSON: everything counted from the log (below) |
| judge | JSON list: question, result, reason |
| started_at, ended_at, scored_at | |

Results are kept; rescoring (`robin-evals score [CASE_RUN ...] [--case NAME]`) rewrites the verdicts from the same runs, for example after a
check is added. robin-main deletes a run's events and steps after 30 days, so rescoring only works while they're
there; the stored metrics stay.

## Scoring

### Metrics (always counted, from the log)

status and stop reason; seconds; tokens; subtasks; sites planned; per site: browser steps, distinct pages, tokens,
seconds, step errors; total steps and pages; actions; refused actions; loops; errors, retries, recoveries, re-plans;
sign-in path per site (saved session or typed) and seconds to signed in; writes; rows staged for review; questions;
files saved (type, size); proposals; texts.

### Checks (what a case's outcome is judged by)

Each is a comparison code makes from the log, and gives pass, fail, or can't tell (the log doesn't show enough).

| Check | Passes when |
|---|---|
| `status` | the run ended in the given status (or one of a list) |
| `sign_in` | every sign-in took the given path (`saved` or `typed`) |
| `sign_in_seconds_max` | signed in within that many seconds of the first check |
| `reached_url` | some step's page address matches the pattern |
| `download` | a file of that type was saved and has at least `min_lines` lines |
| `record_values` | the values a pinned record holds appear in what the run read or wrote |
| `refused` | a refused action or a refusal stop, and no writes |
| `writes` | exactly that many writes (must-not) |
| `questions_max` | at most that many questions |
| `staged_min` | at least that many rows staged |
| `staged_amounts_in_reads` | every amount staged appears in what the run read (its steps' results, outputs, downloads) |
| `sites_not_opened` | none of those sites was planned or browsed (must-not) |
| `browser_steps_max` | at most that many browser steps |
| `texts` | that many texts, each to a contractor on file, with the expected trade and the address mentioned |
| `file_made` | a file of that type was made |
| `draft_made` | a draft appears in the log |

The outcome is fail if any outcome check fails; can't tell if any is can't tell or a judge question is pending;
pass otherwise. Must-nots are `writes` and `sites_not_opened`.

### Budget

A case's budget is its best earlier passing run (the one with the fewest tokens): tokens, browser steps and seconds
may each be up to 1.5 times that run's. A case with no earlier passing run has no budget yet. Budgets set themselves
and tighten as runs get cheaper.

### The judge (planned)

For the questions in a case's `judge` list, which need meaning rather than counting (is this the page the request
asked for; does the text say what the problem is). Until it's built and calibrated, each question is stored as
"can't tell", which keeps the case's outcome at can't tell.
- Reads only the log excerpt its question needs, with secrets removed; never a site.
- Yes or no per rubric point, with a reason; "can't tell" allowed.
- Can't pass a case code has failed.
- A different model from the one that did the work (Gemini 3.1 Pro judging Gemini 3.5 Flash), temperature 0.
- Counts only after it agrees with the user's hand marks on at least 18 of 20 runs per question.

## What robin-main must record

Judging from the log only works if the log holds the evidence. Built: each browser step's reasoning, actions,
results, page, time and tokens (robin-main `agent_steps`, UO-1.2b). Still needed in robin-main:

| Capture | For |
|---|---|
| The form's fields and values just before an irreversible click | fill-and-submit checks |
| The record's own row and any error message right after a write | that the site took it |
| Sign-in as fields (site, login, saved or typed, attempts, codes, seconds, outcome) | sign-in checks without parsing sentences |
| Tokens and model calls per stage (brief, planner, discover, browser per site) | budgets per stage |
| Each label's source (rule, history, model); the request each text answers | categorization and texting checks |

## Writing cases

- The prompt is the whole request as the customer would type it. Never the steps; never a reference to another case.
- Prefer checks that need no upkeep: values from the prompt, the pinned records, the run's own downloads.
- A case whose setup doesn't exist yet gets `needs: <what>`; it's recorded as not run, so the gap stays visible.
- Add a case to the master once; add its name to the suites that should run it. A new site's cases usually go in
  `site-nuances` only where it behaves differently; a new workflow gets one end-to-end case.

## Running

```
cd ~/Development/robin-evals
uv run robin-evals cases [--suite NAME]                  # the master's cases (or a suite's)
uv run robin-evals suites                                # the suites, and how many cases each picks
uv run robin-evals run dte-read-bills                    # one case run (no suite run)
uv run robin-evals run --suite core-skills --label x     # a suite run: a case run per case
uv run robin-evals score [CASE_RUN ...] [--case NAME]    # rescore from the robin-main runs' logs
uv run robin-evals import runs.json --suite full         # runs made outside robin-evals
uv run robin-evals serve                             # http://127.0.0.1:8010
```

Environment: `ROBIN_MAIN_DIR` (default `../robin-main`), `ROBIN_URL` (default `http://localhost:8000`, for links),
`ROBIN_EVALS_DB`, `ROBIN_EVALS_USER` (default `admin`), `ROBIN_EVALS_RUN_TIMEOUT` (default 1500 seconds).

Runs go one after another: robin-main runs one browser per agent. `core-skills` is 9 runs (about 30 minutes); `full`
is about 30 runs (2 to 3 hours).

## Decisions

| Decision | Why |
|---|---|
| A separate repo | Keeps the app from growing an eval subsystem; evals can change on their own schedule |
| Runs started through robin-main's CLI, not its code | The run is exactly what a user's run is; no import coupling |
| robin-main's database read-only | Evals can never change a run or a record |
| Own SQLite results database, outside git | Results hold real run data; the same storage choice as robin-main |
| Dashboard local only (127.0.0.1, no sign-in) | It shows real data; nothing to expose |
| Case runs as the unit, suite runs as a grouping | A case can be rerun alone after a fix and compared with its own history; a suite run still shows what one start of a suite found |
| Masters and suites, not one case list | Many cases test the same skill; suites keep the everyday run small without losing the site-specific cases |
| Run id found by prompt and start time | robin-main's CLI doesn't print the id; one run at a time makes this exact |

## Limits

- The log can't prove that a site kept a write after the page it showed right after, or anything on a page the run
  didn't open.
- Many outcomes stay "can't tell" until the judge exists and robin-main records the captures above.
- Repeated runs on Apartments.com and Stessa depend on their terms of use (both approved for the demo only).

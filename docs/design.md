# robin-evals: design and architecture

How robin-main's agents are evaluated: what a case is, how it runs, how its result is shown and judged, and how the
pieces fit. Why it's built this way is in [plan.md](plan.md).

## Purpose

Run the jobs the business really gives the agent, end to end, on the real sites, and keep every run so each change
to robin-main can be compared with the last. A job crosses sites, files and the business's records (find the bill,
find the lease, follow how the lease was billed before, post it); a skill on its own (signing in, opening a page)
isn't a job and isn't a case. Those are robin-main's own unit tests and sandbox evals.

## Cases, suites, case runs and suite runs

- A **case** is one job: a prompt in the customer's words, never the steps. It's written once, in a master
  (`masters/property_management.yaml`), with how its writes are handled, any files handed over first, and, in your
  words, what a right result is.
- A **suite** is a named pick of a master's cases (`suites/workflows.yaml`: every case).
- A **case run** is one case, run once, with an 8-character id: an ordinary coordinated robin-main run (`bta co
  run`), its final result summed up from the run's log, and your verdict. It's the unit that's judged, compared and
  rerun.
- A **suite run** is one start of a suite, with its own id, grouping the case runs it started.

| Case | The job | Writes |
|---|---|---|
| water-bills-northville | Two properties' water bills, from the city's site, each to its own lease on Apartments.com, following the lease's past charges | held |
| water-bills-marywood | One bill split across a property's active leases by the business's rule | held |
| stessa-learn | Learn from the whole Stessa history how transactions are labeled; each lesson tested | held (it only reads) |
| stessa-categorize-upload | Label an uploaded file of transactions: the backtest (below) | held |
| stessa-categorize | Label what's uncategorized in Stessa | held |
| maintenance-text | Text the right contractor about the newest request | held |
| utility-bills-reuter | Water, gas and electric for a four-unit building, split by square footage with refunds to Unit 1 | held |
| dte-latest-bills | Every DTE account's latest bill, amount and due date, each PDF saved | held (it only reads) |
| building-inspection-email | The city's building department found on the web, one Gmail draft | held |
| rental-certificate-marywood | The city's form from Drive, filled from the records and the lease | held |

## Principles

1. **A case is an ordinary run.** It shows on robin-main's run page with its full log. Nothing about it is special
   to evals; robin-evals starts it through robin-main's CLI, as a user would.
2. **Real sites, real jobs.** Writes are held unless the case runs on test accounts.
3. **You judge the result.** Whether a run did the job right is your yes or no, with a note; the dashboard puts its
   final result beside the last run you said was right. Code settles only what's certain: the must-nots, a
   backtest's accuracy against true labels, and cost.
4. **Judged from the run's own log.** Nothing but the run touches a site.
5. **Separate from the app.** robin-main's database is read-only to robin-evals, and its code is never imported.
   The only things robin-evals does in robin-main are what a user does: start a run, and upload a file.

## Writes

- **held** (the default): every act subagent goes as far as the final submit and stops (`bta co run
  --hold-writes`). The row it would have written, and the past item it follows, are in the final result.
- **live**: writes go through. Only for a case on test accounts, named in its `test_accounts`; a case with live
  writes and no test accounts doesn't load.
- **Must-nots, checked by code**: with writes held, nothing was written; with live writes, every write names one of
  the case's test accounts. A failed must-not fails the case run whatever your verdict.

## Uploads and the backtest

A case can hand the agent files first, through robin-main's file store, as a manager uploading them would (`bta
files add`). `{upload}` in the prompt is the name it got for this case run (a name is used once, so it carries the
case run's id).

The **backtest** is the one case with true answers. Its upload is a **holdout** made from what the business already
has: the newest export the agent downloaded from Stessa, its newest fifth by date, without the columns the agent
should fill in (category, sub-category, property) and those that would give them away (unit, portfolio, tenancy).
The true values stay in robin-evals (`data/truth/`). After the run, code finds the file it made with the most of
those rows (matched by date, name and amount, in any order and with its own column names, such as "Suggested
Category") and counts, per label: rows, how many it gave a value for, how many are right, and the wrong ones. Its
score is an upper bound: the run may look the same transactions up in Stessa, or use lessons learned from a history
that includes them.

## Architecture

```mermaid
flowchart LR
  subgraph evals["robin-evals (this repo)"]
    cases["masters/&lt;area&gt;.yaml (every case)<br/>suites/&lt;name&gt;.yaml (picks)"]
    runner["runner.run_case<br/>uploads, run, sum up"]
    results[("data/results.sqlite3<br/>suite_runs, case_runs")]
    truth[("data/uploads, data/truth<br/>holdouts and their true labels")]
    dash["web.py dashboard<br/>127.0.0.1:8010<br/>your yes or no"]
  end
  subgraph robin["robin-main (the app)"]
    cli["bta co run [--hold-writes]<br/>bta files add"]
    co["coordinator and subagents"]
    db[("data/bta.sqlite3<br/>runs, subagents, writes,<br/>coordinator_turns, questions, files")]
    ui["run pages :8000"]
  end
  sites(["Real sites<br/>Apartments.com, Stessa, city water billing, texts"])

  cases --> runner
  runner -- "upload, then run (subprocess)" --> cli --> co --> sites
  co --> db
  runner --> truth
  runner -- "read-only" --> db
  runner --> results
  dash --> results
  dash -. "links" .-> ui
```

### One case run

```mermaid
sequenceDiagram
  participant U as You
  participant E as robin-evals
  participant R as robin-main CLI
  participant DB as robin-main DB (read-only to evals)
  participant S as results DB
  U->>E: robin-evals run stessa-categorize-upload
  E->>S: case run (id), preparing
  opt the case has uploads
    E->>DB: the newest Stessa export
    E->>E: holdout: newest fifth, labels out, true labels kept
    E->>R: bta files add (as a manager uploads)
  end
  E->>R: bta co run --hold-writes PROMPT
  R->>DB: turns, subagents, held rows, files, answer
  R-->>E: "Run <id> started", then exit
  E->>DB: read the run's log
  E->>S: final result, must-nots, backtest, cost: awaiting your verdict
  U->>E: dashboard: yes or no, with a note
  E->>S: verdict → pass or fail
```

| Part | File | Does |
|---|---|---|
| Master | `masters/<area>.yaml` | Every case once: name, prompt, writes (held or live, with test accounts), uploads, expect, timeout, why |
| Suites | `suites/<name>.yaml` | `master`, then `cases` or `all: true`, less `exclude` |
| Runner | `robin_evals/runner.py` | A case run: its uploads made and added, the run started, its final result, must-nots, backtest and cost summed up; verdicts; the reference (last run judged right) and the budget |
| robin-main access | `robin_evals/robin.py` | Starts a run and adds a file through the CLI; reads runs, subagents, writes, turns, questions and files read-only |
| Results | `robin_evals/store.py` | `suite_runs` and `case_runs` |
| Dashboard | `robin_evals/web.py`, `templates/` | Home (waiting for your verdict, every case's latest runs, suite runs), one case run (its result beside the last one judged right, your yes or no), one case's history, one suite run |
| CLI | `robin_evals/cli.py` | `cases`, `suites`, `run`, `score`, `verdict`, `serve` |

## The final result

What the dashboard shows for a case run, all from the run's log:

- whether the objective was met, the objective and test for done the coordinator set, its answer, and what's left
  for later;
- **written**: each write with its permission, row, whether it was verified, and what the page showed;
- **held**: each write that stopped at the final submit, with its row and the past item it follows (and where that
  was found);
- what it kept for later runs (lessons, facts), the files it saved or made, the questions it asked;
- for the backtest, its accuracy per label and the wrong rows;
- cost: tokens, minutes, coordinator turns, subagents by how they ended, briefs refused.

## The path, and the timeline

A case can name its **path**: the milestones a right run reaches, in order, each `<site>: <verb> "<text>"` (open,
click, pick, type, download, submit) or `<subagent type>: done`; a nested list is a group done in any order, such as
one form's fields. Code scores it from the run's log: each browser action (its page and the element it acted on),
each download, each subagent's end. A milestone is reached in order, out of order, missed, or held (the final
submit, when writes are held). The score is how many were reached in order, and the first that wasn't is where the
run went wrong. A subagent's end can carry the steps it takes itself (`{milestone: 'site-reader: done "..."',
steps: [...]}`): the end counts, and each step counts only when that subagent took it, so a reader that ended done
on someone else's clicks doesn't get them (2026-12-12). Every run, with a path or not, also gets its browser waste: actions, failed actions, actions
repeating one of the same subagent's last four, and loop warnings.

The path is scored a second time against the **steps to use** (2026-12-12): each site-reader and site-editor ends by
reporting the steps a later run should take for its goal, and robin-main keeps only the ones it really took, each
with its page. Strung together in the order the subagents ended, they're scored against the case's browser
milestones (open, click, pick, type, submit) the same way. The two scores differ when a run got there by a long way
round but reports the short way (the steps score higher), or reports steps that skip what it really needed (lower).
Each run also shows how many steps were reported, how many no milestone names, and how many code left out as never
taken.

The **timeline** is one small chart per number, runs in time order: on a case's page, every run of it; on a
suite's page (`/suites/<name>`), each suite run as a column, named by its date and robin-main's commit (a `+` when
robin-main had uncommitted changes), with a table of each case's result, path and waste, and one chart per case for
the metric you pick.

## Judging

- **Result**: fail when a must-not failed; otherwise your verdict (yes: pass, no: fail); "awaiting" until you give
  one. A verdict can be changed.
- **Reference**: the case's latest run you said yes to, shown beside each later run.
- **Budget**: the case's cheapest run you said yes to; a later run over 1.5 times its tokens or time is marked over
  budget (shown, not failed).

## Data model (results database)

**suite_runs**: id, suite, master, label, robin_commit, evals_commit, models, status, cases_total, started_at,
ended_at.

**case_runs**: id, case_name, master, prompt (as run, with the upload's name), writes_mode, run_id, suite_run_id,
label, robin_commit, evals_commit, models, status (preparing, running, ended, not run), cli_tail, prep (the uploads
made), result (pass, fail, awaiting, running, not_run), final, checks, metrics, budget, verdict, verdict_note,
verdict_at, started_at, ended_at, scored_at.

`robin-evals score` sums case runs up again from the same robin-main runs (after the summing up changes). robin-main
deletes a run's events and steps after 30 days; the tables read here stay.

## Running

```
cd ~/Development/robin-evals
uv run robin-evals cases [--suite NAME]
uv run robin-evals run CASE [CASE ...] [--label x] [--repeat N]
uv run robin-evals run --suite workflows [--label x]
uv run robin-evals score [CASE_RUN ...] [--case NAME]
uv run robin-evals verdict CASE_RUN yes|no [--note "..."]
uv run robin-evals serve
```

Environment: `ROBIN_MAIN_DIR` (default `../robin-main`), `ROBIN_URL` (default `http://localhost:8000`, for links),
`ROBIN_EVALS_DATA` (default `data/`), `ROBIN_EVALS_DB`, `ROBIN_EVALS_USER` (default `admin`),
`ROBIN_EVALS_RUN_TIMEOUT` (default 3600 seconds).

Runs go one after another: robin-main runs one browser per agent.

## Decisions

| Decision | Why |
|---|---|
| Real jobs, not skills (2026-12-08) | A skill on its own isn't what the business asks for; what goes wrong is between steps and in judgment (which past charge a bill follows). Skills stay robin-main's unit tests |
| Your verdict decides (2026-12-08) | Expected answers come from you. Code can't tell whether a memo is the business's, and a reference file would need upkeep every month |
| Writes held except on test accounts (2026-12-08) | The cases run on real tenants' leases and the real books |
| A backtest by upload (2026-12-08) | A customer may upload many things; it's the one case with true answers, scored by code |
| A separate repo, robin-main read-only, runs through its CLI | The run is exactly a user's run; evals change on their own schedule |
| Dashboard local only (127.0.0.1, no sign-in); a verdict only from its own pages | It shows real data |
| The skill cases' results kept apart | `data/results-skills-2026-12-05.sqlite3`, from the planner engine; not shown |

## Limits

- The log can't prove a site kept a write after the page it showed right after.
- A backtest's score is an upper bound (above).
- Repeated runs on Apartments.com and Stessa depend on their terms of use.

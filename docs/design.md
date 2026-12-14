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
- A **suite** is a named pick of a master's cases (`suites/workflows.yaml`: every case of property_management;
  `suites/basics.yaml`: the basics master).
- A **case run** is one case, run once, with an 8-character id: an ordinary coordinated robin-main run (`bta co
  run`), its final result summed up from the run's log, and your verdict. It's the unit that's judged, compared and
  rerun.
- A **suite run** is one start of a suite, with its own id, grouping the case runs it started.

| Case | The job | Writes |
|---|---|---|
| water-bill-apartments | The test property's water bill, read from the city's bill (its primary source, not bookkeeping) and posted to its lease on Apartments.com | live, test property |
| single-bill-apartments | A $1 one-time bill, due in 15 days, on the test property's lease | live, test property |
| water-bills-royaloak | A Royal Oak water bill read through BS&A's Pay in Full flow to the bill itself, nothing paid | none (it only reads) |
| stessa-learn | November 2026's common rules for categorizing transactions in Stessa | none (it only reads) |
| stessa-categorize | Label what's uncategorized in Stessa | live, test property |
| stessa-add-transaction | A $1 management-fee transaction for the test property | live, test property |
| dte-latest-bill | The latest DTE bill, amount and due date | none (it only reads) |

`masters/basics.yaml` (suite `basics`) has smaller cases, one skill on one site each; it isn't checked by you yet.
Its Coordinate and Learn cases (2026-12-14) grade the coordinator's own decisions and each learner's lessons (see
[The check](#the-check)).
Earlier cases (Northville and Marywood water bills, the upload backtest, texts, the rental certificate) are commented
out or in git history.

## Principles

1. **A case is an ordinary run.** It shows on robin-main's run page with its full log. Nothing about it is special
   to evals; robin-evals starts it through robin-main's CLI, as a user would.
2. **Real sites, real jobs.** 1748 Wordsworth is the test property (2026-12-12), so the workflow cases write live
   to it; a case can hold its writes instead.
3. **Code scores what it can; you judge the rest.** A case's `check` holds true values code tests (2026-12-12): a case
   run's score is the share that pass (2026-12-13), with its path beside it. Your yes or no, with a note, sits beside
   the score and decides a case with no check. The dashboard puts the final result beside
   the last run you said was right.
4. **Judged from the run's own log.** Nothing but the run touches a site.
5. **Separate from the app.** robin-main's database is read-only to robin-evals, and its code is never imported.
   The only things robin-evals does in robin-main are what a user does: start a run, and upload a file.

## Writes

- **held** (the default): every act subagent goes as far as the final submit and stops (`bta co run
  --hold-writes`). The row it would have written, and the past item it follows, are in the final result.
- **live**: writes go through, to the test property the case's prompt names.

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
    runner["runner.run_case<br/>uploads, run, answers,<br/>sum up and score"]
    results[("data/results.sqlite3<br/>suite_runs, case_runs")]
    truth[("data/uploads, data/truth<br/>holdouts and their true labels")]
    dash["web.py dashboard<br/>127.0.0.1:8010<br/>timelines, results,<br/>your yes or no"]
  end
  subgraph robin["robin-main (the app)"]
    cli["bta co run [--hold-writes]<br/>bta co answer · bta files add"]
    co["coordinator and subagents"]
    db[("data/bta.sqlite3<br/>runs, subagents, writes,<br/>coordinator_turns, questions, files, lessons")]
    fstore[("file store<br/>site exports a run downloaded")]
    ui["run pages :8000"]
  end
  sites(["Real sites<br/>Apartments.com, Stessa, BS&amp;A, DTE"])

  cases --> runner
  runner -- "upload, then run (subprocess)" --> cli --> co --> sites
  co --> db
  co --> fstore
  runner --> truth
  runner -- "read-only" --> db
  runner -- "read-only: the newest export,<br/>truth for grading learners" --> fstore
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
  U->>E: robin-evals run single-bill-apartments
  E->>S: case run (id), preparing
  opt the case has uploads
    E->>DB: the newest Stessa export
    E->>E: holdout: newest fifth, labels out, true labels kept
    E->>R: bta files add (as a manager uploads)
  end
  E->>R: bta co run [--hold-writes] PROMPT
  R->>DB: turns, subagents, writes or held rows, files, answer
  R-->>E: "Run <id> started", then exit
  loop each round of questions, if the case has answers (at most 3)
    E->>R: bta co answer (the case's answers)
  end
  E->>DB: read the run's log
  opt the check has learned
    E->>DB: each learner's kept lessons, the site's newest export
    E->>E: truth worked out from the export, each learner graded
  end
  E->>S: final result, score (the share of checks that pass), path (log and reported steps), waste, cost
  E->>S: result: scored, or awaiting with no check (waiting while the run waits for answers)
  opt you judge
    U->>E: dashboard: yes or no, with a note
    E->>S: verdict, beside the score (the result of a case with no check)
  end
```

| Part | File | Does |
|---|---|---|
| Master | `masters/<area>.yaml` | Every case once: name, prompt, writes (held or live), uploads, path, check, answers, expect, timeout, why |
| Suites | `suites/<name>.yaml` | `master`, then `cases` or `all: true`, less `exclude` |
| Runner | `robin_evals/runner.py` | A case run: its uploads made and added, the run started, its questions answered, its final result, score, backtest and cost summed up; verdicts; the reference (last run judged right) and the budget |
| Check | `robin_evals/check.py` | Each check item, pass or fail, with what was found, the coordinator's decisions among them |
| Learned | `robin_evals/learned.py` | Each learner's kept lessons graded against truth worked out from the business's newest export: precision and recall |
| Path | `robin_evals/path.py` | The path against the run's log and against the steps to use it reports |
| robin-main access | `robin_evals/robin.py` | Starts a run and adds a file through the CLI; reads runs, subagents, writes, turns, questions, files, lessons and a site's newest download read-only |
| Results | `robin_evals/store.py` | `suite_runs` and `case_runs` |
| Dashboard | `robin_evals/web.py`, `templates/` | Every page leads with the score over time (2026-12-13): home (each suite's average score over time, then suite runs, every case's latest runs, waiting for your verdict last), one case run (its case's score over time, its result beside the last one judged right, your yes or no), one case (its metrics over time, the score first, then its history), one suite (one metric over time per case, the score by default), one suite run (its suite's average score over time) |
| CLI | `robin_evals/cli.py` | `cases`, `suites`, `run`, `score`, `verdict`, `serve` |

## The final result

What the dashboard shows for a case run, all from the run's log:

- whether the objective was met, the objective and test for done the coordinator set (and its parts: goal, items,
  each item's parts, not included), its answer, and what's left for later;
- **written**: each write with its permission, row, whether it was verified, and what the page showed;
- **held**: each write that stopped at the final submit, with its row and the past item it follows (and where that
  was found);
- what it kept for later runs (lessons, facts), the files it saved or made, the questions it asked;
- for the backtest, its accuracy per label and the wrong rows;
- for a case with `learned`, each learner's grade: rules judged and right, clear rules found, the wrong and missed
  ones;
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

## The check

A case's `check` is scored by code from the run's final result and its subagents' reports, one item at a time:
`finish` (met or not met; a request refused before it started is not met), `answer_includes` / `answer_excludes`
(numbers by value, dates in any form, other text ignoring case), `nothing_written`, `written` (per site, the write
holding the most of the given texts, plus one item for no other write, counted by item so picks saved one by one on a
row are one), `already_done`, `asked`, `max_rounds`, `labels` (a backtest's share right) and `lessons` (rules found
in what the run kept, its learners' findings or its answer; not-rules every mention of which hedges). Its score is
the share of items that pass.

**`coordinator`** (2026-12-14) scores the coordinator's own decisions from the run's log, apart from whether the
subagents got the job done:

| Field | Item | From |
|---|---|---|
| `parts`, `left_out`, `not_left_out` | the objective has a part; leaves one out; doesn't leave one out | the objective's parts and its not-included list |
| `read`, `not_read` | read a site; didn't | subagents' sites |
| `refused`, `relaunched` | at most n briefs refused by code; at most n sent again for the same goal (same type and site, goals 0.8 alike over the shorter) | subagents |
| `first_finish` | the first finish passed its check | the first finish checker's gaps |
| `max_subagents`, `max_turns` | at most n subagents (checkers not counted); at most n coordinator turns | subagents, turns |

**`learned`** (2026-12-14) grades each learner subagent on the lessons it kept, against truth worked out by code from
the business's own labeled history (`from`: the newest file downloaded from a site; `name` and `labels`: its payee and
label columns), not written by hand:
- **precision**: of the rules its lessons state (a payee and its labels), the share that hold over the whole history:
  the payee's usual labels, and either `holds` (0.8) or more of its rows have them, or the lesson says it varies
  (mixed, usually, when, a stated rate). Payees with fewer than `clear.rows` rows aren't judged.
- **recall**: of the payees with a clear rule in the `period` (`clear.rows` or more labeled rows, `clear.share` of them
  one label), the share it kept a lesson for with those labels.

Payees are read from bank lines without ids, card numbers and dates; a lesson names one when its non-generic words are
close together (a short one maybe abbreviated, the channel such as Zelle optional), after label names are taken out.
Each learner gets two items, `precision` and `recall` its thresholds; no learner is a failing item.

A case can name `answers`: the harness answers each round of the run's questions with them through `bta co answer`
(at most three rounds; a question they don't cover gets "Use your best judgment."). A case without them leaves a
question waiting, which is what an ask case tests.

## Judging

- **Result**: a score, not pass or fail (2026-12-13): the share of the case's check items that pass, with the path's
  milestones reached beside it. Your verdict, if you gave one, is shown beside the score; a case with no check is
  "awaiting" until you give one. A run waiting for answers is "waiting" and scored once it ends.
- **Reference**: the case's latest run you said yes to, shown beside each later run.
- **Budget**: the case's cheapest run you said yes to; a later run over 1.5 times its tokens or time is marked over
  budget (shown, not failed).

## Data model (results database)

**suite_runs**: id, suite, master, label, robin_commit, evals_commit, models, status, cases_total, started_at,
ended_at.

**case_runs**: id, case_name, master, prompt (as run, with the upload's name), writes_mode, run_id, suite_run_id,
label, robin_commit, evals_commit, models, status (preparing, running, ended, not run), cli_tail, prep (the uploads
made), result (scored, judged, awaiting, waiting, running, not_run), final, checks, metrics, budget, verdict, verdict_note,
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

Runs go one after another: robin-main runs one browser per agent. A case's page (and each of its case runs') has a **Rerun this case** button: it starts `robin-evals run CASE
--label "rerun from the dashboard"` in a process of its own (output in `data/reruns/`), and stays off while another case
run or suite run is going.

## Decisions

| Decision | Why |
|---|---|
| Real jobs, not skills (2026-12-08) | A skill on its own isn't what the business asks for; what goes wrong is between steps and in judgment (which past charge a bill follows). Skills stay robin-main's unit tests |
| Your verdict decides (2026-12-08) | Expected answers come from you. Code can't tell whether a memo is the business's, and a reference file would need upkeep every month |
| Code scores a case's check (2026-12-12); a score, not pass or fail, the verdict beside it (2026-12-13) | Basic, re-runnable cases whose true values are known track accuracy and cost over time without a review of every run |
| A test property with live writes (2026-12-12) | 1748 Wordsworth isn't a real tenancy, so writes to it can go through and be checked |
| No test accounts or must-nots (2026-12-13) | Every live case writes to the test property its prompt names; a write the log didn't name it on failed a right run |
| A backtest by upload (2026-12-08) | A customer may upload many things; it's the one case with true answers, scored by code |
| The coordinator graded apart from the job (2026-12-14) | A run can get the job done after a refused brief, a relaunch or a dropped rule; those cost and show where judgment slipped |
| Learner truth from the business's export, by code (2026-12-14) | Hand-written rules go stale and are a sample; the export is every labeled row, so a lesson is judged against all of it |
| A separate repo, robin-main read-only, runs through its CLI | The run is exactly a user's run; evals change on their own schedule |
| Dashboard local only (127.0.0.1, no sign-in); a verdict only from its own pages | It shows real data |
| The skill cases' results kept apart | `data/results-skills-2026-12-05.sqlite3`, from the planner engine; not shown |

## Limits

- The log can't prove a site kept a write after the page it showed right after.
- A backtest's score is an upper bound (above).
- `learned` reads the newest export when scored, so rescoring a past run later judges it against a newer history; a
  closed period (`learn-stessa-october`) moves only if it's relabeled.
- A one-word payee ("Chase") can match a lesson about something else; lessons aren't yet scored on held-out rows or
  for how well their stated strength holds.
- Repeated runs on Apartments.com and Stessa depend on their terms of use.

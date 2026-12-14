# Iterative dev on the property_management cases (2026-12-13)

Rules: `~/Development/run-iterative-dev.txt`. Branch `iterative-dev` in robin-main and robin-evals. No code change;
prompts in `bta/prompts/` and the cases (truth, checks, paths, prompts) only. Eval runs' learned lessons are hidden
after each case run (marked replaced, "eval run"); answers are kept. Goal: checks and steps both 100%; stop a case
after 3 runs with no progress.

## Starting point

| Case | Case run | Checks | Steps | Why short |
|---|---|---|---|---|
| water-bill-apartments | 40c8b9db | 100% | 100% | done |
| stessa-learn | 55fe5c59 | 100% | 100% | done |
| single-bill-apartments | 2439c4cf | 60% | 78% | the write didn't name the lease; asked about the memo (before fix 2); two path steps not needed |
| water-bills-royaloak | 71de6461 | 50% | 100% | a reader's payment-flow clicks logged as writes (fixed by fix 1 since) |
| stessa-categorize | 4f40813e | 100% | 67% | path asked for the Needs Review tab and a property pick already set |
| stessa-add-transaction | c707a851 | 86% | 91% | no sub-category: "Ignore all other rules" put the both-levels rule under not included |
| dte-latest-bill | 22d5c4ab | 67% | 0% | DTE blocked sign-in ("unknown security challenge") |

45 lessons learned by earlier eval runs hidden before starting (2 answers kept).

## Observations

### single-bill-apartments
- The run did the job ($1.00 on the 1748 Wordsworth lease, due today + 15) but the write's row was only amount, due
  date and memo: nothing in the run's record says which lease. A single-row write has no item; a several-row one
  does. Prompt change (coordinator): on a site, a write goes under rows even when there's one, naming its item.
- Path: `type "Wordsworth"` (one way to find the lease) and `click "$1.00"` (a look after saving) aren't needed;
  trimmed to the lease's payments, Add a Bill, amount and date, submit.
- Prompt: "even if there's already one like it", since earlier runs left $1 bills on the test lease.
- Run 1 (`449a94f1`, run `414b64c28f09`): **checks 100%, steps 100%** (from 60% and 78%). The write's row now names
  `1748 Wordsworth St`; the memo went out as a named best guess, no question. But: the first editor found the same
  $1 bill from an earlier run and reported it already done, since an editor doesn't see the requester's words; the
  finish checker caught it ("the request says even if there's already one") and a second editor added it. 1.86M
  tokens (0.95M before), most of it two readers looking for a $1 bill's memo on other properties. **Done.**

### water-bills-royaloak
- Failed only on "nothing written": the reader's Pay a Utility Bill, Review and Pay and Pay Now clicks were logged as
  writes. Fix 1 (only a writer's saved change is a write) should settle it; rerun as is.
- The expect asks for the bill's parts (water, sewer, other); no check tests them, since the amounts change.
- Run 1 (`9b85850f`, run `22566c588185`), no change to the case: **checks 100%, steps 100%** (from 50%). Nothing
  logged as written; the reader went through Pay in Full and Pay Now to the invoice. The answer now gives the parts
  (sewer $64.44, water $37.26, ready-to-serve $31.40, $133.10 due 12/28/2026), from fix 3's reader line. 0.61M
  tokens, 4 minutes. **Done.**

### stessa-categorize
- Checks 100%. Path missed `click "Needs Review"` (the run found the transaction another way) and `click "Linh's
  Portfolio"` (the property was already set). Neither is needed: trimmed to the transactions page and the two picks.
- Its labels (Gusto TAX as Management Fees / Property Management) are a judgment the checks don't test; worth your
  look. With eval lessons hidden, each run now learns the business's labels afresh.
- Run 1 (`a2ac1f3f`, run `b629c9ca54ab`): **checks 100%, steps 100%** (steps from 67%). **But it cleared a real
  transaction's property**: the editor's third pick was "click on 'Linh's Portfolio' in the dropdown to see if it
  deselects it", on a field that saves the moment it's picked, and the coordinator then called the blank property
  "a portfolio-level expense". The glossary says every transaction gets a property. Transaction: 11/18/26 GUSTO TAX,
  -$305.94, now Management Fees / Property Management with no property. **Your Stessa needs it set back.** No check
  can say "property not blank" today (check.py matches text), so the case scores 100% anyway. Recommended prompt line
  for the site-editor, not made here since no case fails on it: on a field that saves when picked, pick only the
  row's values, never to try something out. 1.38M tokens, 8 minutes.

### stessa-add-transaction
- No sub-category. The coordinator listed "All other rules" under not included, from the prompt's "Ignore all other
  rules", and so dropped the industry's both-levels rule. The precedent it read also had no sub-category.
- Prompt reworded to what the phrase was for: "...for $1, even if there's already one this month. Use $1, not the
  usual fee amount." (management fees recur monthly, and earlier runs left $1 ones this month).
- Run 1 (`326b770d`, run `a3463533a90a`): **checks 100%** (from 86%): the sub-category is set. Steps 91%: the editor
  clicked Save, then picked the sub-category on the saved transaction (Stessa saves a pick at once), so "Save" came
  before one pick. A valid way to the same result: Save moved into the form's any-order group and the run rescored,
  **steps 100%**. The old run (`c707a851`) stays at 86% and 91%, since it really lacked the sub-category. 0.96M
  tokens; the coordinator's first editor brief was refused by code and redrafted. The row also carried a unit "1748"
  from the lessons that the form's Tenancy list doesn't have; reported as missing, harmless. **Done.**

### dte-latest-bill
- **It isn't a security challenge.** In the baseline run and both runs here, the sign-in landed on DTE's maintenance
  page ("We're conducting system maintenance. We estimate to be back online by 6:00 a.m. on Sunday, December 13").
  robin-main's sign-in code labels any failed sign-in it can't place "unknown security challenge"; the coordinator's
  first answer said maintenance, the finish checker called that unbacked (the record only had the code's label), and
  the coordinator changed its answer to the wrong reason.
- Run 1 (`0567a140`, run `048c2848cace`) and run 2 (`45db5ae3`, run `f6c4d945a34e`): **checks 67%, steps 0%**, no
  change. Still the maintenance page in the agent's browser on Sunday evening, while a plain request to DTE's sign-in
  pages gets the real page: most likely the agent's persistent Chrome profile keeps the redirect from the maintenance
  window. **Stopped**: nothing in the prompts or the case can reach it.

## Later (asked 2026-12-13)
- Cases that grade the coordinator itself, and the knowledge each learner run keeps.

## Final report

### Numbers

| Case | Before (checks / steps) | After | Runs | Tokens | What did it |
|---|---|---|---|---|---|
| water-bill-apartments | 100% / 100% | 100% / 100% | 0 | – | already there |
| stessa-learn | 100% / 100% | 100% / 100% | 0 | – | already there |
| single-bill-apartments | 60% / 78% | **100% / 100%** | 1 | 1.86M | coordinator prompt: a site write names its item; path trimmed; prompt says to add it even if one's there |
| water-bills-royaloak | 50% / 100% | **100% / 100%** | 1 | 0.61M | nothing: fix 1 (only a writer's saved change is a write) |
| stessa-categorize | 100% / 67% | **100% / 100%** | 1 | 1.38M | path trimmed to what the job needs |
| stessa-add-transaction | 86% / 91% | **100% / 100%** | 1 | 0.96M | prompt says what "Ignore all other rules" was for; Save in the form's any-order group |
| dte-latest-bill | 67% / 0% | 67% / 0% | 2 | 0.49M | stopped: DTE's maintenance page |

6 of 7 at 100% on both, from 2. Six case runs, 5.3M tokens. One prompt change in robin-main (the coordinator's).

### What needs you
1. **Stessa:** the 11/18/26 GUSTO TAX transaction (-$305.94) lost its property in the categorize run (an exploratory
   pick on a field that saves when picked). Set it back; and judge its label (Management Fees / Property Management).
2. **DTE:** most likely the agent's Chrome profile holds the maintenance redirect. Open DTE's sign-in once in the
   agent's browser profile (or clear its cached redirect) and rerun `dte-latest-bill`. The todo item "sign in to
   DTE by hand" is likely not needed.
3. **Test leases and books:** each run of the writing cases leaves a real $1 bill or $1 transaction on 1748
   Wordsworth; the prompts now say to add one anyway, but they pile up.

### What I saw across cases
- **The agent mostly does the job; the cases were stricter than the job.** Three of the five cases were short on
  steps that weren't needed (a lease search, a click after saving, a tab, a pick of a value already set, the order of
  Save and a pick). Paths now hold only what the job needs, with any-order groups where order doesn't matter.
- **Checks can't see a field left empty or changed for the worse.** The categorize run scored 100% after clearing a
  property. check.py matches text only.
- **Words in a request carry further than meant.** "Ignore all other rules" removed an industry rule; "even if
  there's already one" reaches the coordinator and checker but not the editor, who saw the earlier $1 bill and
  stopped. The finish checker caught it, at the cost of a second editor.
- **Cost goes to looking for precedent.** single-bill spent 1.3M of 1.86M tokens on two readers looking for a $1
  bill's memo on other leases, for a memo that's a best guess anyway.
- **Hidden eval lessons work:** each run learned afresh (4 lessons hidden over the six runs), and the categorize run
  still matched the business's labels from its own reading.

### Recommended next (code, outside this engagement's rules)
1. Sign-in: report what the sign-in saw (maintenance, a captcha, a wrong password) instead of "unknown security
   challenge" for everything; the coordinator and checker then give the true reason.
2. Site-editor: on a field that saves when picked, never pick to try something out (a prompt line, untested here).
3. check.py: a field check (`written: {field: Property, not_empty: true}` or "unchanged") so a cleared value fails.
4. Hand the requester's words to write subagents, so an editor doesn't stop on "already done" the request overrides.

### Grading the coordinator and each learner run (asked 2026-12-13; a design for review, built in `grading-2026-12-14.md`)

**The coordinator**, apart from whether the subagents got the job done. Scored by code from the run's log, as a
`coordinator` part of any case's check, plus a few cases built to test one decision:
- Objective: each item's parts include what the case names (e.g. "sub-category"), and *not included* leaves none of
  them out. Would have caught stessa-add-transaction directly.
- Sources: which sites it read, and that a primary source was read before any copy (`read: [bsaonline]`,
  `not_read: [stessa]`).
- Briefs: refused briefs, relaunches of the same brief, facts handed in given_facts that were in its knowledge.
- Questions: asked only when the case says only the requester knows; none otherwise.
- Finish: the first finish passes its check (no gap the checker had to send back); the answer names every write.
- Cost: turns and subagents against the case's cheapest right run.
- Dedicated cases: a request with a copy and a primary source; one with a vague "ignore" phrase; one where the right
  move is to ask; one where a subagent fails and the right move is another route.

**Each learner run**, graded wherever a learner runs (not only in learn cases), against truth computed by code from
the business's own labeled history rather than written by hand:
- Precision: each rule a learner states (payee -> category, sub-category, property) checked against the export: right,
  wrong, or stated as fixed for a payee whose labels are mixed.
- Recall: of the payees with a clear rule in the history (say 5+ rows, 95%+ one label), the share it found.
- Usefulness: the learner's lessons alone applied to a held-out newest share of rows (the existing holdout upload),
  scored for accuracy, so a lesson is judged by what it gets right next.
- Calibration: the strength it gives each lesson against how often that lesson holds on the held-out rows.
- Shown per learner subagent on the case run page, and over time like the other scores.

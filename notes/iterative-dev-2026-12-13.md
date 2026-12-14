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
- Not reachable without you: DTE's sign-in ends in a security challenge. One rerun to see whether it still does.

## Later (asked 2026-12-13)
- Cases that grade the coordinator itself, and the knowledge each learner run keeps.

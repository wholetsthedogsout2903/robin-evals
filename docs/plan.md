# Plan: workflow evals, judged by the user

2026-12-08. Builder file: nothing here is agent-read. Replaces the skill-by-site plan of 2026-12-03 (in git history).

## Why

The runs that matter are whole jobs: "post water bills for 2 Northville properties" crossed a city's water billing
site and Apartments.com, found each property's lease, and posted a bill on each; its memo left out the billing period
because the coordinator copied a charge from another lease instead of the lease's own. No skill case (sign in, open
a page, read a list) would have caught that. The user's direction: a suite of runs like this; sign-in issues aren't
a workflow.

## What was decided (user, 2026-12-08)

1. **Writes are fine on test accounts.** Every case holds writes unless it names its test accounts.
2. **Expected answers come from the user.** The dashboard shows each run's final result; the user says yes or no.
3. **A backtest by upload.** Customers may upload many things, so handing the agent a file of transactions to label
   is a fair job; its newest fifth of the history, without labels, is scored against the true ones.

## Next

- Run the suite on the current robin-main and give verdicts; the first yes per case sets its reference and budget.
- A live-write case once a test property exists with a bill to post (Apartments.com's test lease, and a source for
  its bill).
- A backtest the agent hasn't seen: labels from a period after the lessons were learned, or a property kept out of
  learning.
- Cases added as the business gives the agent new kinds of work; each problem a live run shows becomes a case, or a
  note on one, with its fix (robin-main EV-7b).

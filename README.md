# robin-evals

Workflow evals for [robin-main](../robin-main)'s agents on the real sites. Each case is an ordinary robin-main run;
cases are written once in a master and picked into suites. Every case runs as its own case run, with an id; starting
a suite makes a suite run, with an id, grouping its case runs. A local dashboard shows suite runs, each case's
history, and each case run.

```
uv sync
uv run robin-evals suites                    # the suites
uv run robin-evals run --suite core-skills   # one case per skill (9 case runs, about 30 minutes)
uv run robin-evals run dte-read-bills        # one case run on its own
uv run robin-evals serve                    # dashboard at http://127.0.0.1:8010
```

- Every case: [`masters/property_management.yaml`](masters/property_management.yaml); suites: [`suites/`](suites/)
- Design and architecture: [`docs/design.md`](docs/design.md)
- Plan and reasoning: [`docs/plan.md`](docs/plan.md)

Results (`data/`) hold real run data and stay out of git.

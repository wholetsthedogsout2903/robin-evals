# robin-evals

Workflow evals for [robin-main](../robin-main)'s agents on the real sites. Each case is an ordinary robin-main run;
each suite run gets an id and is stored in a results database; a local dashboard shows every suite, and each case
suite by suite.

```
uv sync
uv run robin-evals run --label "baseline"   # run the suite (about 30 runs, 2 to 3 hours)
uv run robin-evals serve                    # dashboard at http://127.0.0.1:8010
```

- Cases: [`cases/property_management.yaml`](cases/property_management.yaml)
- Design and architecture: [`docs/design.md`](docs/design.md)
- Plan and reasoning: [`docs/plan.md`](docs/plan.md)

Results (`data/`) hold real run data and stay out of git.

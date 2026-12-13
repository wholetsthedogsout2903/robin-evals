# robin-evals

Workflow evals for [robin-main](../robin-main)'s agents on the real sites. Each case is one real job, in the
customer's words ("post water bills for 2 Northville properties"), run end to end by robin-main's coordinator as an
ordinary run. Writes are held at the final submit, except on test accounts. Whether the result is right is your
verdict: a yes or no on the dashboard, which shows each run's final result beside the last one you said was right.

```
uv sync
uv run robin-evals cases                            # the cases
uv run robin-evals run water-bills-northville       # one case run
uv run robin-evals run --suite workflows            # every case, one after another (about 2 hours)
uv run robin-evals serve                            # the dashboard: http://127.0.0.1:8010 (a case's page can rerun it)
uv run robin-evals verdict CASE_RUN yes --note "…"  # or give a verdict from the terminal
```

- Every case: [`masters/property_management.yaml`](masters/property_management.yaml); suites: [`suites/`](suites/)
- Design and architecture: [`docs/design.md`](docs/design.md)
- Why it's built this way, and what's next: [`docs/plan.md`](docs/plan.md)

Results and uploads (`data/`) hold real run data and stay out of git.

"""robin-evals run | score | import | serve."""

import argparse

from robin_evals import store, suite


def main() -> None:
    p = argparse.ArgumentParser(prog="robin-evals", description="Workflow evals for robin-main's agents")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run a suite: each case as an ordinary robin-main run, scored from its log")
    r.add_argument("--pack", default="property_management")
    r.add_argument("--case", action="append", help="run only this case (repeatable)")
    r.add_argument("--label", default="")
    r.add_argument("--repeat", type=int, default=1)

    s = sub.add_parser("score", help="score (or rescore) a suite from its runs' logs")
    s.add_argument("suite")

    i = sub.add_parser("import", help="record runs made outside a suite (JSON list of {case, run_id, prompt})")
    i.add_argument("file")
    i.add_argument("--pack", default="property_management")
    i.add_argument("--label", default="")

    v = sub.add_parser("serve", help="the dashboard, on this machine only")
    v.add_argument("--port", type=int, default=8010)

    a = p.parse_args()
    store.init()
    if a.cmd == "run":
        print(f"Suite {suite.run_suite(a.pack, a.label, a.case, a.repeat)} done")
    elif a.cmd == "score":
        suite.score_suite(a.suite)
        print(f"Scored suite {a.suite}")
    elif a.cmd == "import":
        print(f"Suite {suite.import_runs(a.pack, a.label, a.file)}")
    elif a.cmd == "serve":
        import uvicorn
        uvicorn.run("robin_evals.web:app", host="127.0.0.1", port=a.port)


if __name__ == "__main__":
    main()

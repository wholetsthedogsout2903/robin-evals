"""robin-evals suites | run | score | import | serve."""

import argparse

from robin_evals import store, suite


def main() -> None:
    p = argparse.ArgumentParser(prog="robin-evals", description="Workflow evals for robin-main's agents")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("suites", help="list the suites and how many cases each picks")

    r = sub.add_parser("run", help="run a suite: each case as an ordinary robin-main run, scored from its log")
    r.add_argument("suite", nargs="?", default="core-skills", help="a suite in suites/ (default: core-skills)")
    r.add_argument("--case", action="append", help="run only this case of the suite (repeatable)")
    r.add_argument("--label", default="")
    r.add_argument("--repeat", type=int, default=1)

    s = sub.add_parser("score", help="score (or rescore) a suite run from its runs' logs")
    s.add_argument("suite_run")

    i = sub.add_parser("import", help="record runs made outside `run` (JSON list of {case, run_id, prompt})")
    i.add_argument("file")
    i.add_argument("--suite", default="full")
    i.add_argument("--label", default="")

    v = sub.add_parser("serve", help="the dashboard, on this machine only")
    v.add_argument("--port", type=int, default=8010)

    a = p.parse_args()
    store.init()
    if a.cmd == "suites":
        for sp in suite.list_suites():
            _, cases = suite.load_suite(sp["name"])
            runnable = [c for c in cases if not c.get("needs")]
            print(f"{sp['name']:16} {len(runnable):3} runnable / {len(cases):3} cases  {sp.get('description', '')}")
    elif a.cmd == "run":
        print(f"Suite run {suite.run_suite(a.suite, a.label, a.case, a.repeat)} done")
    elif a.cmd == "score":
        suite.score_suite_run(a.suite_run)
        print(f"Scored suite run {a.suite_run}")
    elif a.cmd == "import":
        print(f"Suite run {suite.import_runs(a.suite, a.label, a.file)}")
    elif a.cmd == "serve":
        import uvicorn
        uvicorn.run("robin_evals.web:app", host="127.0.0.1", port=a.port)


if __name__ == "__main__":
    main()

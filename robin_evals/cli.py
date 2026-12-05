"""robin-evals cases | suites | run | score | import | serve.

Every case runs as its own case run, with its own id. Starting a suite makes a suite run, with its own id, that
groups the case runs it started."""

import argparse

from robin_evals import runner, store


def main() -> None:
    p = argparse.ArgumentParser(prog="robin-evals", description="Workflow evals for robin-main's agents")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("cases", help="list the master's cases (or a suite's)")
    c.add_argument("--suite")

    sub.add_parser("suites", help="list the suites and how many cases each picks")

    r = sub.add_parser("run", help="run cases, each as its own case run (an ordinary robin-main run, scored)")
    r.add_argument("case", nargs="*", help="case names from the master")
    r.add_argument("--suite", help="a suite run: every case the suite picks, each as its own case run")
    r.add_argument("--label", default="")
    r.add_argument("--repeat", type=int, default=1, help="case runs per case")

    s = sub.add_parser("score", help="rescore case runs from their robin-main runs' logs")
    s.add_argument("case_run", nargs="*", help="case run ids (default: every case run)")
    s.add_argument("--case", help="every case run of this case")

    i = sub.add_parser("import", help="record runs made outside robin-evals (JSON list of {case, run_id, prompt})")
    i.add_argument("file")
    i.add_argument("--label", default="")
    i.add_argument("--suite", help="group them as one suite run of this suite")

    v = sub.add_parser("serve", help="the dashboard, on this machine only")
    v.add_argument("--port", type=int, default=8010)

    a = p.parse_args()
    store.init()
    if a.cmd == "cases":
        cases = runner.load_suite(a.suite)[1] if a.suite else runner.load_master()
        for case in cases:
            print(f"{case['name']:34} {case.get('skill', ''):26} {case.get('site', ''):22}"
                  + (f" not runnable yet: {case['needs']}" if case.get("needs") else ""))
    elif a.cmd == "suites":
        for sp in runner.list_suites():
            _, cases = runner.load_suite(sp["name"])
            runnable = [x for x in cases if not x.get("needs")]
            print(f"{sp['name']:16} {len(runnable):3} runnable / {len(cases):3} cases  {sp.get('description', '')}")
    elif a.cmd == "run":
        if bool(a.case) == bool(a.suite):
            p.error("name one or more cases, or --suite NAME (not both)")
        if a.suite:
            print(f"Suite run {runner.run_suite(a.suite, a.label, a.repeat)} done")
        else:
            print(f"{len(runner.run_cases(runner.find_cases(a.case), label=a.label, repeat=a.repeat))} case run(s) done")
    elif a.cmd == "score":
        if a.case_run:
            for cr in a.case_run:
                runner.score_case_run(cr)
            print(f"Rescored {len(a.case_run)} case run(s)")
        else:
            print(f"Rescored {runner.rescore(a.case)} case run(s)")
    elif a.cmd == "import":
        print(f"Imported {len(runner.import_runs(a.file, label=a.label, suite=a.suite))} case run(s)")
    elif a.cmd == "serve":
        import uvicorn
        uvicorn.run("robin_evals.web:app", host="127.0.0.1", port=a.port)


if __name__ == "__main__":
    main()

"""robin-evals cases | suites | run | score | verdict | serve.

Every case runs as its own case run, with its own id, through robin-main's coordinator. Starting a suite makes a
suite run, with its own id, that groups the case runs it started. Whether a run's result is right is your verdict:
on the dashboard, or with `verdict`."""

import argparse

from robin_evals import runner, store


def main() -> None:
    p = argparse.ArgumentParser(prog="robin-evals", description="Workflow evals for robin-main's agents")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("cases", help="list the master's cases (or a suite's)")
    c.add_argument("--suite")

    sub.add_parser("suites", help="list the suites and how many cases each picks")

    r = sub.add_parser("run", help="run cases, each as its own case run (an ordinary coordinated robin-main run)")
    r.add_argument("case", nargs="*", help="case names from the master")
    r.add_argument("--suite", help="a suite run: every case the suite picks, each as its own case run")
    r.add_argument("--label", default="")
    r.add_argument("--repeat", type=int, default=1, help="case runs per case")

    s = sub.add_parser("score", help="sum up case runs again from their robin-main runs' logs")
    s.add_argument("case_run", nargs="*", help="case run ids (default: every case run)")
    s.add_argument("--case", help="every case run of this case")

    v = sub.add_parser("verdict", help="your yes or no on a case run's result")
    v.add_argument("case_run")
    v.add_argument("verdict", choices=["yes", "no"])
    v.add_argument("--note", default="", help="what's right or wrong about it")

    w = sub.add_parser("serve", help="the dashboard, on this machine only")
    w.add_argument("--port", type=int, default=8010)

    a = p.parse_args()
    store.init()
    if a.cmd == "cases":
        cases = runner.load_suite(a.suite)[1] if a.suite else runner.load_master()
        for case in cases:
            print(f"{case['name']:30} writes {runner.writes_mode(case):5}  {case['prompt'][:70]}")
    elif a.cmd == "suites":
        for sp in runner.list_suites():
            print(f"{sp['name']:16} {len(runner.load_suite(sp['name'])[1]):3} cases  {sp.get('description', '')}")
    elif a.cmd == "run":
        if bool(a.case) == bool(a.suite):
            p.error("name one or more cases, or --suite NAME (not both)")
        if a.suite:
            print(f"Suite run {runner.run_suite(a.suite, a.label, a.repeat)} done")
        else:
            print(f"{len(runner.run_cases(runner.find_cases(a.case), label=a.label, repeat=a.repeat))} case run(s) done")
        print("Give your verdicts on the dashboard: uv run robin-evals serve")
    elif a.cmd == "score":
        if a.case_run:
            for cr in a.case_run:
                runner.score_case_run(cr)
            print(f"Summed up {len(a.case_run)} case run(s) again")
        else:
            print(f"Summed up {runner.rescore(a.case)} case run(s) again")
    elif a.cmd == "verdict":
        cr = runner.set_verdict(a.case_run, a.verdict, a.note)
        print(f"{cr['id']} {cr['case_name']}: {a.verdict} -> {cr['result']}")
    elif a.cmd == "serve":
        import uvicorn
        uvicorn.run("robin_evals.web:app", host="127.0.0.1", port=a.port)


if __name__ == "__main__":
    main()

"""The dashboard: suite runs and every case's case runs; one suite run; one case's history; one case run. Reads the
results database only; links go to robin-main's run pages. Local only: it binds to 127.0.0.1 and has no sign-in."""

import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from robin_evals import runner, store
from robin_evals.config import ROBIN_URL

app = FastAPI(title="robin-evals")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["dt"] = lambda ts: time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""
templates.env.globals["robin_url"] = ROBIN_URL

RESULT_KEYS = ("pass", "fail", "cant_tell", "not_run")
LABELS = {"pass": "pass", "fail": "fail", "cant_tell": "?", "not_run": "—"}
templates.env.globals["short"] = LABELS


def counts(rows: list[dict]) -> dict:
    return {k: sum(1 for r in rows if (r["result"] or "not_run") == k) for k in RESULT_KEYS}


def totals(rows: list[dict]) -> dict:
    return {"tokens": sum((r["metrics"] or {}).get("tokens") or 0 for r in rows),
            "seconds": sum((r["metrics"] or {}).get("seconds") or 0 for r in rows)}


def page(request: Request, template: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, template, ctx)


@app.get("/", response_class=HTMLResponse)
def index(request: Request, suite: str = ""):
    """Suite runs (newest first), then each case with its latest case runs."""
    store.init()
    srs = store.query("SELECT * FROM suite_runs " + ("WHERE suite = ? " if suite else "") +
                      "ORDER BY started_at DESC LIMIT 20", *([suite] if suite else []))
    for sr in srs:
        rows = store.query("SELECT result, metrics FROM case_runs WHERE suite_run_id = ?", sr["id"])
        sr.update(counts=counts(rows), n=len(rows), **totals(rows))
    names = [c["name"] for c in (runner.load_suite(suite)[1] if suite else runner.load_master())]
    master = {c["name"]: c for c in runner.load_master()}
    cases = []
    for name in names:
        history = store.query("SELECT id, result, run_id, started_at, suite_run_id FROM case_runs "
                              "WHERE case_name = ? ORDER BY started_at DESC LIMIT 10", name)
        cases.append({"name": name, "skill": master[name].get("skill", ""), "site": master[name].get("site", ""),
                      "needs": master[name].get("needs"), "history": history})
    latest = [c["history"][0] for c in cases if c["history"]]
    return page(request, "index.html", suite_runs=srs, cases=cases, suite=suite, latest=counts(latest),
                never=sum(1 for c in cases if not c["history"]),
                suite_names=[s["name"] for s in runner.list_suites()])


@app.get("/suite-runs/{suite_run_id}", response_class=HTMLResponse)
def suite_run_page(request: Request, suite_run_id: str):
    """One suite run: each case run it started, compared with the same suite's previous run."""
    store.init()
    sr = store.one("SELECT * FROM suite_runs WHERE id = ?", suite_run_id)
    if not sr:
        raise HTTPException(status_code=404, detail="Suite run not found")
    rows = store.query("SELECT * FROM case_runs WHERE suite_run_id = ? ORDER BY started_at", suite_run_id)
    earlier = store.one("SELECT id FROM suite_runs WHERE suite = ? AND started_at < ? ORDER BY started_at DESC "
                        "LIMIT 1", sr["suite"], sr["started_at"])
    before = {r["case_name"]: r for r in store.query("SELECT * FROM case_runs WHERE suite_run_id = ?",
                                                      earlier["id"])} if earlier else {}
    sr.update(counts=counts(rows), n=len(rows), **totals(rows))
    return page(request, "suite_run.html", sr=sr, rows=rows, before=before, earlier=earlier)


@app.get("/cases/{case_name}", response_class=HTMLResponse)
def case_page(request: Request, case_name: str):
    """One case: its definition and every case run of it, newest first."""
    store.init()
    case = {c["name"]: c for c in runner.load_master()}.get(case_name)
    rows = store.query("SELECT * FROM case_runs WHERE case_name = ? ORDER BY started_at DESC", case_name)
    if not case and not rows:
        raise HTTPException(status_code=404, detail="Case not found")
    return page(request, "case.html", name=case_name, case=case or {}, rows=rows, counts=counts(rows))


@app.get("/case-runs/{case_run_id}", response_class=HTMLResponse)
def case_run_page(request: Request, case_run_id: str):
    """One case run: its verdicts, checks, judge questions and metrics, and the case run before it."""
    store.init()
    cr = store.one("SELECT * FROM case_runs WHERE id = ?", case_run_id)
    if not cr:
        raise HTTPException(status_code=404, detail="Case run not found")
    prev = store.one("SELECT * FROM case_runs WHERE case_name = ? AND started_at < ? ORDER BY started_at DESC LIMIT 1",
                     cr["case_name"], cr["started_at"])
    return page(request, "case_run.html", cr=cr, prev=prev)

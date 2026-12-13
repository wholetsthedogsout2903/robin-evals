"""The dashboard: the case runs waiting for your verdict, every case and its history, suite runs; one case run with
its final result and the yes or no you give it. Reads and writes only the results database; links go to robin-main's
run pages. Local only: it binds to 127.0.0.1 and has no sign-in, so a form is taken only from its own pages."""

import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from robin_evals import charts, config, runner, store
from robin_evals.config import ROBIN_URL

app = FastAPI(title="robin-evals")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["dt"] = lambda ts: time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""
templates.env.filters["num"] = lambda n: f"{n:,}" if isinstance(n, (int, float)) else (n or "")
templates.env.filters["pct"] = lambda a, b: f"{100 * a / b:.0f}%" if b else "–"
templates.env.globals["robin_url"] = ROBIN_URL
templates.env.globals["metrics"] = charts.METRICS
templates.env.filters["show"] = lambda v, key: charts.show(key, v)
templates.env.filters["value"] = lambda m, key: charts.value(m, key)

RESULT_KEYS = ("pass", "fail", "awaiting", "running", "not_run")


def counts(rows: list[dict]) -> dict:
    return {k: sum(1 for r in rows if (r["result"] or "not_run") == k) for k in RESULT_KEYS}


def page(request: Request, template: str, **ctx) -> HTMLResponse:
    return templates.TemplateResponse(request, template, ctx)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    """Suites over time and suite runs, then each case with its latest case runs, then what waits for your
    verdict."""
    store.init()
    waiting = store.query("SELECT * FROM case_runs WHERE result = 'awaiting' ORDER BY started_at DESC")
    cases = []
    for c in runner.load_master():
        history = store.query("SELECT id, result, verdict, run_id, started_at, metrics FROM case_runs "
                              "WHERE case_name = ? ORDER BY started_at DESC LIMIT 12", c["name"])
        cases.append({**c, "mode": runner.writes_mode(c), "history": history})
    srs = store.query("SELECT * FROM suite_runs ORDER BY started_at DESC LIMIT 20")
    for sr in srs:
        sr["counts"] = counts(store.query("SELECT result FROM case_runs WHERE suite_run_id = ?", sr["id"]))
    return page(request, "index.html", waiting=waiting, cases=cases, suite_runs=srs, suites=runner.list_suites())


@app.get("/case-runs/{case_run_id}", response_class=HTMLResponse)
def case_run_page(request: Request, case_run_id: str):
    """One case run: its final result, the must-nots, cost, your verdict; and the last run you judged right."""
    store.init()
    cr = store.one("SELECT * FROM case_runs WHERE id = ?", case_run_id)
    if not cr:
        raise HTTPException(status_code=404, detail="Case run not found")
    case = runner.case_of(cr) or {}
    ref = runner.reference(cr["case_name"])
    if ref and ref["id"] == cr["id"]:
        ref = runner.reference(cr["case_name"], cr["started_at"])
    nxt = store.one("SELECT id FROM case_runs WHERE result = 'awaiting' AND id != ? ORDER BY started_at DESC LIMIT 1",
                    cr["id"])
    return page(request, "case_run.html", cr=cr, case=case, ref=ref, next_waiting=nxt, busy=runner.in_progress(),
                mode=runner.writes_mode(case) if case else "")


def _same_origin(request: Request) -> bool:
    src = request.headers.get("origin") or request.headers.get("referer")
    return not src or urlsplit(src).netloc == request.headers.get("host")


@app.post("/case-runs/{case_run_id}/verdict")
async def verdict(request: Request, case_run_id: str):
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="Verdicts come from this dashboard only")
    form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
    try:
        runner.set_verdict(case_run_id, form.get("verdict", ""), form.get("note", ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    go = form.get("then") or f"/case-runs/{case_run_id}"
    return RedirectResponse(go if go.startswith("/") else "/", status_code=303)


@app.get("/screenshots/{run_id}/{name}")
def screenshot(run_id: str, name: str):
    """A robin-main run's screenshot, read from its screenshots folder: only a run id and an image file name."""
    if not (re.fullmatch(r"[A-Za-z0-9_-]+", run_id) and re.fullmatch(r"[A-Za-z0-9_-]+\.(png|jpe?g)", name)):
        raise HTTPException(status_code=404)
    path = config.ROBIN_SCREENSHOTS / run_id / name
    if not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path)


@app.get("/cases/{case_name}", response_class=HTMLResponse)
def case_page(request: Request, case_name: str):
    """One case: its definition and every case run of it, newest first."""
    store.init()
    case = {c["name"]: c for c in runner.load_master()}.get(case_name)
    rows = store.query("SELECT * FROM case_runs WHERE case_name = ? ORDER BY started_at DESC", case_name)
    if not case and not rows:
        raise HTTPException(status_code=404, detail="Case not found")
    timeline = [{"key": k, "title": t, "note": note, "svg": charts.line(k, [
        {"x": time.strftime("%b %-d %H:%M", time.localtime(r["started_at"])), "y": charts.value(r["metrics"], k),
         "href": f"/case-runs/{r['id']}", "tip": f"{r['id']} · {(r['result'] or 'not run').replace('_', ' ')}"}
        for r in reversed(rows)])} for k, t, note in charts.METRICS]
    return page(request, "case.html", name=case_name, case=case or {}, rows=rows, counts=counts(rows),
                mode=runner.writes_mode(case) if case else "", timeline=timeline, busy=runner.in_progress(),
                started=request.query_params.get("rerun") == "started")


@app.post("/cases/{case_name}/rerun")
def rerun(request: Request, case_name: str):
    """One new case run of this case, started in the background; back to the case's page, where it shows."""
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="Reruns start from this dashboard only")
    store.init()
    try:
        runner.start_rerun(case_name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return RedirectResponse(f"/cases/{case_name}?rerun=started", status_code=303)


@app.get("/suites/{name}", response_class=HTMLResponse)
def suite_page(request: Request, name: str, metric: str = "path"):
    """A suite over time: each of its suite runs, left to right, with each case's result and numbers; and for one
    metric, a timeline per case."""
    store.init()
    try:
        spec, cases = runner.load_suite(name)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Suite not found")
    metric = metric if metric in charts.TITLES else "path"
    srs = store.query("SELECT * FROM suite_runs WHERE suite = ? ORDER BY started_at", name)
    by = {}
    for r in store.query("SELECT * FROM case_runs WHERE suite_run_id IN (SELECT id FROM suite_runs WHERE suite = ?) "
                         "ORDER BY started_at", name):
        by[(r["case_name"], r["suite_run_id"])] = r   # with --repeat, the suite run's last one of a case
    x = lambda sr: time.strftime("%b %-d", time.localtime(sr["started_at"])) + f" {sr['robin_commit'] or ''}"
    grid = [{"case": c["name"], "cells": [by.get((c["name"], sr["id"])) for sr in srs]} for c in cases]
    timeline = [{"case": g["case"], "svg": charts.line(metric, [
        {"x": x(sr), "y": charts.value((cr or {}).get("metrics"), metric),
         "href": f"/case-runs/{cr['id']}" if cr else "",
         "tip": (f"{cr['id']} · {(cr['result'] or 'not run').replace('_', ' ')}" if cr else "not run")
                + (f" · {sr['label']}" if sr.get("label") else "")}
        for sr, cr in zip(srs, g["cells"])])} for g in grid]
    return page(request, "suite.html", name=name, spec=spec, suite_runs=srs, grid=grid, metric=metric,
                timeline=timeline, note={k: n for k, _, n in charts.METRICS}[metric])


@app.get("/suite-runs/{suite_run_id}", response_class=HTMLResponse)
def suite_run_page(request: Request, suite_run_id: str):
    store.init()
    sr = store.one("SELECT * FROM suite_runs WHERE id = ?", suite_run_id)
    if not sr:
        raise HTTPException(status_code=404, detail="Suite run not found")
    rows = store.query("SELECT * FROM case_runs WHERE suite_run_id = ? ORDER BY started_at", suite_run_id)
    return page(request, "suite_run.html", sr=sr, rows=rows, counts=counts(rows))

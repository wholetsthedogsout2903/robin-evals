"""The dashboard: every suite run, each case run by run, and one suite run in full. Reads the results
database only; links go to robin-main's run pages. Local only: it binds to 127.0.0.1 and has no sign-in."""

import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from robin_evals import store
from robin_evals.config import ROBIN_URL

app = FastAPI(title="robin-evals")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["dt"] = lambda ts: time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""
templates.env.globals["robin_url"] = ROBIN_URL

RESULT_KEYS = ("pass", "fail", "cant_tell", "not_run", "not_scored")


def summary(suite: dict, rows: list[dict]) -> dict:
    counts = {k: sum(1 for r in rows if (r["result"] or "not_scored") == k) for k in RESULT_KEYS}
    return {**suite, "counts": counts, "n": len(rows),
            "tokens": sum((r["metrics"] or {}).get("tokens") or 0 for r in rows),
            "seconds": sum((r["metrics"] or {}).get("seconds") or 0 for r in rows)}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, suite: str = ""):
    """Every suite run, newest first (or one suite's), and each case's result run by run."""
    store.init()
    runs = store.query("SELECT * FROM suite_runs " + ("WHERE suite = ? " if suite else "") +
                       "ORDER BY started_at DESC LIMIT 12", *([suite] if suite else []))
    results = {r["id"]: store.query("SELECT * FROM results WHERE suite_run_id = ? ORDER BY id", r["id"]) for r in runs}
    cases: dict = {}
    for r in reversed(runs):
        for res in results[r["id"]]:
            c = cases.setdefault(res["case_name"], {"skill": res["skill"] or "other", "site": res["site"], "cells": {}})
            c["cells"][r["id"]] = res
    by_skill: dict = {}
    for name, c in cases.items():
        by_skill.setdefault(c["skill"], []).append((name, c))
    names = [x["suite"] for x in store.query("SELECT DISTINCT suite FROM suite_runs ORDER BY suite")]
    return templates.TemplateResponse(request, "index.html", {
        "runs": [summary(r, results[r["id"]]) for r in runs], "by_skill": by_skill, "suite": suite,
        "suite_names": names})


@app.get("/runs/{suite_run_id}", response_class=HTMLResponse)
def suite_run_page(request: Request, suite_run_id: str):
    """One suite run in full, compared with the suite's run before it."""
    store.init()
    sr = store.one("SELECT * FROM suite_runs WHERE id = ?", suite_run_id)
    if not sr:
        raise HTTPException(status_code=404, detail="Suite run not found")
    rows = store.query("SELECT * FROM results WHERE suite_run_id = ? ORDER BY id", suite_run_id)
    earlier = store.one("SELECT id FROM suite_runs WHERE suite = ? AND started_at < ? ORDER BY started_at DESC LIMIT 1",
                        sr["suite"], sr["started_at"])
    before = {r["case_name"]: r for r in store.query("SELECT * FROM results WHERE suite_run_id = ?", earlier["id"])} \
        if earlier else {}
    return templates.TemplateResponse(request, "suite.html", {
        "suite": summary(sr, rows), "rows": rows, "before": before, "earlier": earlier})

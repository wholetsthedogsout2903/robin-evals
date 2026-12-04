"""The dashboard: every suite, each case suite by suite, and one suite's results in full. Reads the results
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
def index(request: Request):
    store.init()
    suites = store.query("SELECT * FROM suites ORDER BY started_at DESC LIMIT 12")
    results = {s["id"]: store.query("SELECT * FROM results WHERE suite_id = ? ORDER BY id", s["id"]) for s in suites}
    cases: dict = {}
    for s in reversed(suites):
        for r in results[s["id"]]:
            c = cases.setdefault(r["case_name"], {"skill": r["skill"] or "other", "site": r["site"], "cells": {}})
            c["cells"][s["id"]] = r
    by_skill: dict = {}
    for name, c in cases.items():
        by_skill.setdefault(c["skill"], []).append((name, c))
    return templates.TemplateResponse(request, "index.html", {
        "suites": [summary(s, results[s["id"]]) for s in suites], "by_skill": by_skill})


@app.get("/suites/{suite_id}", response_class=HTMLResponse)
def suite_page(request: Request, suite_id: str):
    store.init()
    suite = store.one("SELECT * FROM suites WHERE id = ?", suite_id)
    if not suite:
        raise HTTPException(status_code=404, detail="Suite not found")
    rows = store.query("SELECT * FROM results WHERE suite_id = ? ORDER BY id", suite_id)
    earlier = store.one("SELECT id FROM suites WHERE started_at < ? ORDER BY started_at DESC LIMIT 1",
                        suite["started_at"])
    before = {r["case_name"]: r for r in store.query("SELECT * FROM results WHERE suite_id = ?", earlier["id"])} \
        if earlier else {}
    return templates.TemplateResponse(request, "suite.html", {
        "suite": summary(suite, rows), "rows": rows, "before": before, "earlier": earlier})

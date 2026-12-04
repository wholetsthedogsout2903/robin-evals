"""The results database: one row per suite run (a suite's cases run once, with an id), one row per case run inside
it. Its own SQLite file, never robin-main's."""

import json
import sqlite3
from contextlib import contextmanager

from robin_evals.config import RESULTS_DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS suite_runs (
  id TEXT PRIMARY KEY, suite TEXT, master TEXT, label TEXT, robin_commit TEXT, evals_commit TEXT, models TEXT, status TEXT,
  started_at REAL, ended_at REAL, cases_total INTEGER, notes TEXT
);
CREATE TABLE IF NOT EXISTS results (
  id INTEGER PRIMARY KEY AUTOINCREMENT, suite_run_id TEXT, case_name TEXT, skill TEXT, site TEXT, agent_id TEXT,
  repeat INTEGER DEFAULT 1, run_id TEXT, prompt TEXT, result TEXT, outcome TEXT, budget TEXT, must_not TEXT,
  checks TEXT, metrics TEXT, judge TEXT, scored_at REAL, created_at REAL
);
CREATE INDEX IF NOT EXISTS results_suite_run ON results(suite_run_id, id);
CREATE INDEX IF NOT EXISTS results_case ON results(case_name);
"""
JSON_COLS = {"models", "checks", "metrics", "judge"}


@contextmanager
def conn():
    RESULTS_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(RESULTS_DB, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.executescript(SCHEMA)


def _decode(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in JSON_COLS & d.keys():
        if d[k] is not None:
            d[k] = json.loads(d[k])
    return d


def query(sql: str, *args) -> list[dict]:
    with conn() as c:
        return [_decode(r) for r in c.execute(sql, args).fetchall()]


def one(sql: str, *args) -> dict | None:
    rows = query(sql, *args)
    return rows[0] if rows else None


def execute(sql: str, *args) -> int:
    with conn() as c:
        return c.execute(sql, [json.dumps(a) if isinstance(a, (dict, list)) else a for a in args]).lastrowid

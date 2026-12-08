"""The results database. A case run is one case, run once, with an id: the unit that's judged and compared. A suite
run is one start of a suite, with an id, grouping the case runs it started. A case started on its own has no suite
run. Its own SQLite file, never robin-main's."""

import json
import sqlite3
from contextlib import contextmanager

from robin_evals import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS suite_runs (
  id TEXT PRIMARY KEY, suite TEXT, master TEXT, label TEXT, robin_commit TEXT, evals_commit TEXT, models TEXT,
  status TEXT, cases_total INTEGER, started_at REAL, ended_at REAL
);
CREATE TABLE IF NOT EXISTS case_runs (
  id TEXT PRIMARY KEY, case_name TEXT, master TEXT, prompt TEXT, writes_mode TEXT, run_id TEXT, suite_run_id TEXT,
  label TEXT, robin_commit TEXT, evals_commit TEXT, models TEXT, status TEXT, cli_tail TEXT, prep TEXT,
  result TEXT, final TEXT, checks TEXT, metrics TEXT, budget TEXT,
  verdict TEXT, verdict_note TEXT, verdict_at REAL,
  started_at REAL, ended_at REAL, scored_at REAL
);
CREATE INDEX IF NOT EXISTS case_runs_case ON case_runs(case_name, started_at);
CREATE INDEX IF NOT EXISTS case_runs_suite_run ON case_runs(suite_run_id, started_at);
"""
JSON_COLS = {"models", "prep", "final", "checks", "metrics", "budget"}


@contextmanager
def conn():
    config.RESULTS_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.RESULTS_DB, timeout=30)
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
        return c.execute(sql, [json.dumps(a, default=str) if isinstance(a, (dict, list)) else a for a in args]).lastrowid

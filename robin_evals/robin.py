"""Everything robin-evals knows about robin-main: starting a run through its CLI, and reading a run's log from its
database, read-only. robin-main's code isn't imported, so the two repos only share the database's shape."""

import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from robin_evals.config import ROBIN_DB, ROBIN_DIR, RUN_TIMEOUT, RUN_USER

JSON_COLS = {"report", "output", "review_rows", "items", "fields", "data"}


def _ro():
    c = sqlite3.connect(f"file:{ROBIN_DB}?mode=ro", uri=True, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def query(sql: str, *args) -> list[dict]:
    c = _ro()
    try:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()
    for d in rows:
        for k in JSON_COLS & d.keys():
            if isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except ValueError:
                    pass
    return rows


def run(run_id: str) -> dict | None:
    rows = query("SELECT * FROM runs WHERE id = ?", run_id)
    return rows[0] if rows else None


def subtasks(run_id: str) -> list[dict]:
    return query("SELECT * FROM subtasks WHERE run_id = ? ORDER BY idx", run_id)


def events(run_id: str) -> list[dict]:
    return query("SELECT * FROM events WHERE run_id = ? ORDER BY id", run_id)


def steps(run_id: str) -> list[dict]:
    try:
        return query("SELECT * FROM agent_steps WHERE run_id = ? ORDER BY id", run_id)
    except sqlite3.OperationalError:  # a robin-main from before the step log
        return []


def files(run_id: str) -> list[dict]:
    return query("SELECT name, path, size FROM files WHERE run_id = ?", run_id)


def records(collection: str) -> list[dict]:
    """The current version of each active business record of a collection, plus every record's display name (for
    following links)."""
    rows = query("SELECT id, collection, fields FROM business_records b WHERE status = 'active' AND version = "
                 "(SELECT MAX(version) FROM business_records WHERE id = b.id)")
    return rows


def commit() -> str:
    return _git(ROBIN_DIR)


def _git(path: Path) -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=path, capture_output=True, text=True,
                              timeout=5).stdout.strip()
    except Exception:
        return ""


def models() -> dict:
    """The models robin-main is configured with (its settings file), for the suite's record."""
    try:
        import yaml
        return (yaml.safe_load((ROBIN_DIR / "config" / "settings.yaml").read_text()) or {}).get("models", {})
    except Exception:
        return {}


def start_run(prompt: str, agent: str | None = None) -> tuple[str | None, str]:
    """Runs one task through robin-main's CLI, as an ordinary run, and returns its id and the CLI's last output."""
    t0 = time.time()
    cmd = ["uv", "run", "bta", "run", "--user", RUN_USER] + (["--agent", agent] if agent else []) + [prompt]
    try:
        p = subprocess.run(cmd, cwd=ROBIN_DIR, capture_output=True, text=True, timeout=RUN_TIMEOUT)
        tail = (p.stdout + p.stderr)[-600:]
    except subprocess.TimeoutExpired:
        tail = f"timed out after {RUN_TIMEOUT}s"
    rows = query("SELECT id FROM runs WHERE created_at >= ? AND prompt = ? ORDER BY created_at DESC LIMIT 1",
                 t0 - 1, prompt)
    return (rows[0]["id"] if rows else None), tail


def path_of(url: str) -> str:
    """A page's address with record ids and query values replaced (as robin-main's site map does)."""
    u = urlsplit(url or "")
    if not u.netloc:
        return ""
    segs = ["*" if re.search(r"\d", s) or len(s) > 30 else s for s in u.path.split("/")]
    keys = sorted({k for k, _ in parse_qsl(u.query, keep_blank_values=True)})
    return u.netloc + "/".join(segs) + ("?" + "&".join(f"{k}=*" for k in keys) if keys else "")

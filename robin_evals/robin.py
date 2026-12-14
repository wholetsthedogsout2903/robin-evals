"""Everything robin-evals knows about robin-main: starting a coordinated run and adding a file to the file store,
both through its CLI as a user would, and reading a run's log from its database, read-only. robin-main's code isn't
imported, so the two repos only share the CLI and the database's shape."""

import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path

from robin_evals.config import ROBIN_DB, ROBIN_DIR, RUN_TIMEOUT, RUN_USER

JSON_COLS = {"report", "flags", "brief", "row", "origin", "items", "answers", "fields", "data"}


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


def subagents(run_id: str) -> list[dict]:
    return query("SELECT seq, ref, type, kind, status, brief, report, tokens, seconds, ended_at FROM subagents "
                 "WHERE run_id = ? ORDER BY seq", run_id)


def steps(run_id: str) -> list[dict]:
    """Each browser step a run's subagents took: the page, and what the browser agent did and what came of it."""
    return query("SELECT subtask_index, step, ts, url, data FROM agent_steps WHERE run_id = ? ORDER BY ts, id", run_id)


def event_counts(run_id: str, types: tuple[str, ...]) -> dict[str, int]:
    rows = query(f"SELECT type, COUNT(*) n FROM events WHERE run_id = ? AND type IN ({','.join('?' * len(types))}) "
                 "GROUP BY type", run_id, *types)
    return {r["type"]: r["n"] for r in rows}


def last_screenshots(run_id: str) -> dict[int, str]:
    """Each browser subagent's last screenshot, by its seq: the page as it was when it finished."""
    rows = query("SELECT subtask_index, screenshot_ref FROM agent_steps WHERE run_id = ? AND screenshot_ref IS NOT NULL "
                 "ORDER BY id", run_id)
    return {r["subtask_index"]: r["screenshot_ref"] for r in rows}


def writes(run_id: str) -> list[dict]:
    return query("SELECT permission, target, row, description, verified, evidence FROM writes WHERE run_id = ? "
                 "ORDER BY id", run_id)


def turns(run_id: str) -> int:
    return query("SELECT COUNT(*) n FROM coordinator_turns WHERE run_id = ?", run_id)[0]["n"]


def open_question(run_id: str) -> dict | None:
    rows = query("SELECT items, answers FROM questions WHERE run_id = ? AND answers IS NULL ORDER BY id DESC LIMIT 1",
                 run_id)
    return rows[0] if rows else None


def answer(run_id: str, answers: list[str], timeout: int | None = None) -> str:
    """Answers a waiting run's questions through its CLI, as the requester would, and lets it run on. Returns the
    CLI's last output."""
    try:
        p = subprocess.run(["uv", "run", "bta", "co", "answer", run_id], cwd=ROBIN_DIR, input="\n".join(answers) + "\n",
                           capture_output=True, text=True, timeout=timeout or RUN_TIMEOUT)
        return (p.stdout + p.stderr)[-600:]
    except subprocess.TimeoutExpired:
        return f"timed out after {timeout or RUN_TIMEOUT}s while running on after its answers"


def questions(run_id: str) -> list[dict]:
    return query("SELECT items, answers FROM questions WHERE run_id = ? ORDER BY id", run_id)


def lessons(run_id: str) -> list[dict]:
    """The lessons a run kept, by who kept them (a learner's ref, the coordinator), hidden or replaced ones too."""
    return query("SELECT source, lesson FROM lessons WHERE run_id = ? ORDER BY created_at", run_id)


def files(run_id: str) -> list[dict]:
    return query("SELECT name, path, size, origin, created_at FROM files WHERE run_id = ? ORDER BY created_at", run_id)


def file_named(name: str) -> dict | None:
    rows = query("SELECT name, path, size, origin FROM files WHERE name = ? ORDER BY created_at DESC LIMIT 1", name)
    return rows[0] if rows else None


def latest_download(site: str, name_starts: str = "", ext: str = "") -> dict | None:
    """The newest file a run downloaded from a site, e.g. its latest export."""
    for f in query("SELECT name, path, size, origin, created_at FROM files ORDER BY created_at DESC"):
        o = f["origin"] if isinstance(f["origin"], dict) else {}
        if (o.get("kind") == "downloaded" and o.get("site") == site and f["name"].startswith(name_starts)
                and f["name"].lower().endswith(ext.lower())):
            return f
    return None


def commit() -> str:
    """robin-main's commit, with a + when it has uncommitted changes, so a timeline shows what was really run."""
    c = _git(ROBIN_DIR)
    try:
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROBIN_DIR,
                               capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        dirty = ""
    return c + "+" if c and dirty else c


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


def add_file(path: Path, name: str) -> str:
    """Adds a file to robin-main's file store, as a manager uploading it would. Returns an error, or ''."""
    p = subprocess.run(["uv", "run", "bta", "files", "add", str(path), "--name", name, "--user", RUN_USER],
                       cwd=ROBIN_DIR, capture_output=True, text=True, timeout=120)
    return "" if p.returncode == 0 else (p.stdout + p.stderr)[-400:]


def start_run(prompt: str, hold_writes: bool, timeout: int | None = None) -> tuple[str | None, str]:
    """Runs one task through the coordinator, as an ordinary run, and returns its id and the CLI's last output.
    With hold_writes, act subagents go as far as the final submit and stop there."""
    t0 = time.time()
    cmd = ["uv", "run", "bta", "co", "run", "--user", RUN_USER] + (["--hold-writes"] if hold_writes else []) + [prompt]
    try:
        p = subprocess.run(cmd, cwd=ROBIN_DIR, capture_output=True, text=True, timeout=timeout or RUN_TIMEOUT)
        out = p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:
        out = f"{e.stdout or ''}\ntimed out after {timeout or RUN_TIMEOUT}s"
        out = out.decode() if isinstance(out, bytes) else out
    m = re.search(r"Run (\w+) started \(coordinator\)", out)
    if m:
        return m.group(1), out[-600:]
    rows = query("SELECT id FROM runs WHERE created_at >= ? AND prompt = ? ORDER BY created_at DESC LIMIT 1",
                 t0 - 1, prompt)
    return (rows[0]["id"] if rows else None), out[-600:]

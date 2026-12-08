"""Each case runs as its own case run through the coordinator; its final result is summed up from the run's log;
must-nots are code's; the result is the user's verdict; a backtest is scored against the true labels; the dashboard
takes verdicts only from its own pages. Uses a small stand-in for robin-main's database with opaque values."""

import csv
import io
import json
import sqlite3
import time

import pytest
import yaml

ROBIN_SCHEMA = """
CREATE TABLE runs (id TEXT, prompt TEXT, status TEXT, stop_reason TEXT, stop_detail TEXT, report TEXT, tokens INTEGER,
  flags TEXT, started_at REAL, ended_at REAL, created_at REAL);
CREATE TABLE subagents (run_id TEXT, seq INTEGER, ref TEXT, type TEXT, kind TEXT, status TEXT, brief TEXT, report TEXT,
  tokens INTEGER, seconds REAL);
CREATE TABLE writes (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, permission TEXT, target TEXT, row TEXT,
  description TEXT, verified INTEGER, evidence TEXT);
CREATE TABLE coordinator_turns (run_id TEXT, turn INTEGER);
CREATE TABLE questions (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, items TEXT, answers TEXT);
CREATE TABLE files (name TEXT, path TEXT, size INTEGER, origin TEXT, run_id TEXT, created_at REAL);
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    robin_db = tmp_path / "robin.sqlite3"
    c = sqlite3.connect(robin_db)
    c.executescript(ROBIN_SCHEMA)
    c.commit()
    c.close()
    from robin_evals import config, robin, runner, store
    monkeypatch.setattr(robin, "ROBIN_DB", robin_db)
    monkeypatch.setattr(config, "RESULTS_DB", tmp_path / "results.sqlite3")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    (tmp_path / "masters").mkdir()
    (tmp_path / "suites").mkdir()
    monkeypatch.setattr(config, "MASTERS_DIR", tmp_path / "masters")
    monkeypatch.setattr(config, "SUITES_DIR", tmp_path / "suites")
    monkeypatch.setattr(runner, "DEFAULT_MASTER", "m")
    monkeypatch.setattr(robin, "commit", lambda: "abc")
    monkeypatch.setattr(robin, "models", lambda: {"executor": "e"})
    return tmp_path, robin_db, runner, store


def master(tmp, cases):
    (tmp / "masters" / "m.yaml").write_text(yaml.safe_dump({"cases": cases}))


def db(robin_db, sql, *args):
    c = sqlite3.connect(robin_db)
    c.execute(sql, args)
    c.commit()
    c.close()


def add_run(robin_db, run_id, prompt="p", tokens=1000, answer="A", held=(), written=(), seconds=60):
    now = time.time()
    db(robin_db, "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?)", run_id, prompt, "completed", None, None,
       json.dumps({"objective": "O", "done_test": "T", "objective_met": True, "answer": answer,
                   "kept_for_later": ["K1"], "left_for_later": []}), tokens, "{}", now, now + seconds, now)
    db(robin_db, "INSERT INTO coordinator_turns VALUES (?, 1)", run_id)
    for i, row in enumerate(held):
        db(robin_db, "INSERT INTO subagents VALUES (?,?,?,?,?,?,?,?,?,?)", run_id, i + 1, f"site-editor-{i + 1}",
           "site-editor", "act", "held",
           json.dumps({"write_permission": "P", "row": [{"name": k, "value": v} for k, v in row.items()],
                       "precedent_level": "same item", "precedent": [{"name": "k", "value": "old"}]}),
           json.dumps({"final": "stopped at the final submit"}), 10, 1.0)
    for row in written:
        db(robin_db, "INSERT INTO writes (run_id, permission, target, row, description, verified, evidence) "
                     "VALUES (?,?,?,?,?,?,?)", run_id, "P", "site", json.dumps(row), "shown on the page", 1, "")


def fake_runs(monkeypatch, robin_db, **kw):
    from robin_evals import robin
    started = []

    def start(prompt, hold_writes, timeout=None):
        rid = f"r{time.time_ns()}"
        started.append({"prompt": prompt, "hold": hold_writes})
        add_run(robin_db, rid, prompt, **kw)
        return rid, f"Run {rid} started (coordinator)"
    monkeypatch.setattr(robin, "start_run", start)
    return started


def test_a_case_runs_through_the_coordinator_with_writes_held_and_waits_for_the_users_verdict(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "a", "prompt": "do a"}, {"name": "b", "prompt": "do b"}])
    (tmp / "suites" / "all.yaml").write_text("master: m\nall: true\n")
    started = fake_runs(monkeypatch, robin_db, held=[{"k": "v1"}])
    sr = runner.run_suite("all", log=lambda *_: None)
    assert [s["hold"] for s in started] == [True, True]   # writes are held unless the case says live
    rows = store.query("SELECT * FROM case_runs WHERE suite_run_id = ? ORDER BY started_at", sr)
    assert [r["case_name"] for r in rows] == ["a", "b"] and len({r["id"] for r in rows}) == 2
    cr = rows[0]
    assert cr["result"] == "awaiting" and cr["verdict"] is None
    f = cr["final"]
    assert f["answer"] == "A" and f["objective_met"] and f["kept_for_later"] == ["K1"]
    assert f["held"] == [{"ref": "site-editor-1", "permission": "P", "row": {"k": "v1"}, "precedent": {"k": "old"},
                          "precedent_level": "same item", "final": "stopped at the final submit"}]
    assert cr["checks"] == [{"name": "nothing written", "result": "pass", "found": "no writes"}]
    assert cr["metrics"]["held"] == 1 and cr["metrics"]["turns"] == 1 and cr["budget"] == {"state": "none"}

    assert runner.set_verdict(cr["id"], "yes", "right")["result"] == "pass"
    assert runner.set_verdict(rows[1]["id"], "no", "wrong memo")["result"] == "fail"
    assert runner.reference("a")["id"] == cr["id"]
    with pytest.raises(ValueError):
        runner.set_verdict(cr["id"], "maybe")


def test_a_write_that_went_through_when_held_fails_the_case_run_whatever_the_verdict(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "a", "prompt": "do a"}])
    fake_runs(monkeypatch, robin_db, written=[{"k": "v"}])
    cr = runner.run_case(runner.find_cases(["a"])[0])
    assert store.one("SELECT result FROM case_runs WHERE id = ?", cr)["result"] == "fail"
    assert runner.set_verdict(cr, "yes")["result"] == "fail"


def test_live_writes_need_test_accounts_and_each_write_must_name_one(env, monkeypatch):
    tmp, robin_db, runner, store = env
    with pytest.raises(ValueError):
        runner.writes_mode({"name": "x", "writes": "live"})
    master(tmp, [{"name": "a", "prompt": "do a", "writes": "live", "test_accounts": ["Test Lease"]}])
    started = fake_runs(monkeypatch, robin_db, written=[{"lease": "Test Lease 1"}, {"lease": "Someone Else"}])
    cr = runner.run_case(runner.find_cases(["a"])[0])
    row = store.one("SELECT * FROM case_runs WHERE id = ?", cr)
    assert started[0]["hold"] is False and row["writes_mode"] == "live"
    assert row["checks"][0]["result"] == "fail" and "1 write(s) name no test account" in row["checks"][0]["found"]


def test_the_budget_is_the_cheapest_run_the_user_judged_right(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "a", "prompt": "do a"}])
    fake_runs(monkeypatch, robin_db, tokens=1000)
    first = runner.run_case(runner.find_cases(["a"])[0])
    runner.set_verdict(first, "yes")
    fake_runs(monkeypatch, robin_db, tokens=2000)
    second = runner.run_case(runner.find_cases(["a"])[0])
    b = store.one("SELECT budget FROM case_runs WHERE id = ?", second)["budget"]
    assert b["state"] == "over" and b["over"] == ["tokens"] and b["from"] == first


def _csv(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def test_a_holdout_is_uploaded_without_its_labels_and_the_runs_labeled_file_is_scored_against_them(env, monkeypatch):
    tmp, robin_db, runner, store = env
    from robin_evals import robin
    src = tmp / "export.csv"
    src.write_text(_csv([{"Date": f"01/{d:02d}/2026", "Name": f"n{d}", "Amount": f"{d}.50", "Cat": f"c{d % 2}",
                          "Sub-Cat": f"s{d}", "Hint": "h"} for d in range(1, 11)]))
    db(robin_db, "INSERT INTO files VALUES (?,?,?,?,?,?)", "Export (3).csv", str(src), 1,
       json.dumps({"kind": "downloaded", "site": "site-a"}), "old", 1.0)
    added = []
    monkeypatch.setattr(robin, "add_file", lambda path, name: added.append((path.read_text(), name)) or "")
    master(tmp, [{"name": "bt", "prompt": "Label {upload}", "uploads": [{"name": "Rows {id}.csv", "holdout": {
        "from": {"site": "site-a", "name_starts": "Export", "ext": ".csv"}, "date": "Date", "share": 0.3,
        "labels": ["Cat", "Sub-Cat"], "hide": ["Hint"], "match": ["Date", "Name", "Amount"]}}]}])
    started = []

    def start(prompt, hold_writes, timeout=None):
        started.append(prompt)
        add_run(robin_db, "r0", prompt)
        # the run's labeled copy: other order, its own column names, one label wrong and one left blank
        out = tmp / "labeled.csv"
        out.write_text(_csv([
            {"Date": "2026-01-10", "Name": "N10", "Amount": "$10.5", "Suggested Cat": "c0", "Sub-Cat": "s10"},
            {"Date": "01/08/2026", "Name": "n8", "Amount": "8.50", "Suggested Cat": "c1", "Sub-Cat": ""},
            {"Date": "01/09/2026", "Name": "n9", "Amount": "9.50", "Suggested Cat": "c1", "Sub-Cat": "s9"}]))
        db(robin_db, "INSERT INTO files VALUES (?,?,?,?,?,?)", "labeled.csv", str(out), 1,
           json.dumps({"kind": "run output"}), "r0", 2.0)
        return "r0", ""
    monkeypatch.setattr(robin, "start_run", start)

    cr = runner.run_case(runner.find_cases(["bt"])[0])
    upload, name = added[0]
    assert name == f"Rows {cr}.csv" and started == [f"Label Rows {cr}.csv"]
    header = upload.splitlines()[0]
    assert header == "Date,Name,Amount" and len(upload.splitlines()) == 4   # the newest 3, no labels, nothing hidden
    bt = store.one("SELECT final FROM case_runs WHERE id = ?", cr)["final"]["backtest"]
    assert bt["file"] == "labeled.csv" and bt["matched"] == 3 and bt["rows"] == 3
    cat, sub = bt["labels"]["Cat"], bt["labels"]["Sub-Cat"]
    assert cat["column"] == "Suggested Cat" and (cat["rows"], cat["answered"], cat["right"]) == (3, 3, 2)
    assert sub["column"] == "Sub-Cat" and (sub["rows"], sub["answered"], sub["right"]) == (3, 2, 2)
    assert cat["wrong"] == [{"row": {"Date": "01/08/2026", "Name": "n8", "Amount": "8.50"}, "true": "c0", "got": "c1"}]


def test_a_case_whose_upload_cant_be_made_isnt_run(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "bt", "prompt": "Label {upload}", "uploads": [{"name": "R.csv", "holdout": {
        "from": {"site": "nowhere"}, "date": "D", "labels": ["L"], "match": ["D"]}}]}])
    started = fake_runs(monkeypatch, robin_db)
    cr = store.one("SELECT * FROM case_runs WHERE id = ?", runner.run_case(runner.find_cases(["bt"])[0]))
    assert started == [] and cr["result"] == "not_run" and "nothing downloaded" in cr["cli_tail"]


def test_the_dashboard_shows_the_result_and_takes_a_verdict_only_from_its_own_pages(env, monkeypatch):
    tmp, robin_db, runner, store = env
    from fastapi.testclient import TestClient
    from robin_evals import web
    master(tmp, [{"name": "a", "prompt": "do a", "expect": "E"}])
    fake_runs(monkeypatch, robin_db, held=[{"memo": "M1"}], answer="the answer")
    cr = runner.run_case(runner.find_cases(["a"])[0])
    c = TestClient(web.app)
    home = c.get("/").text
    assert "Waiting for your verdict (1)" in home and cr in home
    pg = c.get(f"/case-runs/{cr}").text
    assert "the answer" in pg and "M1" in pg and "Yes, right" in pg and "E" in pg
    assert c.post(f"/case-runs/{cr}/verdict", data={"verdict": "yes"},
                  headers={"origin": "http://evil.example"}).status_code == 403
    r = c.post(f"/case-runs/{cr}/verdict", data={"verdict": "no", "note": "memo lacks the period"},
               headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303
    row = store.one("SELECT * FROM case_runs WHERE id = ?", cr)
    assert (row["verdict"], row["verdict_note"], row["result"]) == ("no", "memo lacks the period", "fail")
    assert "Waiting for your verdict (0)" in c.get("/").text
    assert c.get("/cases/a").status_code == 200

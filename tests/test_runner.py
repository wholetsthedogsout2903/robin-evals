"""Each case runs as its own case run through the coordinator; its final result is summed up from the run's log;
a case with checks gets a score, the share that pass, the user's verdict beside it; a case without is the verdict; a backtest is scored against the true labels; the dashboard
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
  tokens INTEGER, seconds REAL, ended_at REAL);
CREATE TABLE writes (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, permission TEXT, target TEXT, row TEXT,
  description TEXT, verified INTEGER, evidence TEXT);
CREATE TABLE coordinator_turns (run_id TEXT, turn INTEGER);
CREATE TABLE questions (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, items TEXT, answers TEXT);
CREATE TABLE files (name TEXT, path TEXT, size INTEGER, origin TEXT, run_id TEXT, created_at REAL);
CREATE TABLE agent_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, subtask_index INTEGER, step INTEGER,
  screenshot_ref TEXT, ts REAL, url TEXT, data TEXT);
CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, type TEXT);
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
        db(robin_db, "INSERT INTO subagents VALUES (?,?,?,?,?,?,?,?,?,?,NULL)", run_id, i + 1, f"site-editor-{i + 1}",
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
    assert cr["checks"] == []
    assert cr["metrics"]["held"] == 1 and cr["metrics"]["turns"] == 1 and cr["budget"] == {"state": "none"}

    assert runner.set_verdict(cr["id"], "yes", "right")["result"] == "judged"
    assert runner.set_verdict(rows[1]["id"], "no", "wrong memo")["result"] == "judged"
    assert runner.reference("a")["id"] == cr["id"]
    with pytest.raises(ValueError):
        runner.set_verdict(cr["id"], "maybe")


def test_live_writes_go_through_with_no_test_accounts_named(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "a", "prompt": "do a", "writes": "live"}])
    started = fake_runs(monkeypatch, robin_db, written=[{"lease": "L1"}])
    cr = runner.run_case(runner.find_cases(["a"])[0])
    row = store.one("SELECT * FROM case_runs WHERE id = ?", cr)
    assert started[0]["hold"] is False and row["writes_mode"] == "live" and row["result"] == "awaiting"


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
    assert (row["verdict"], row["verdict_note"], row["result"]) == ("no", "memo lacks the period", "judged")
    assert "Waiting for your verdict (0)" in c.get("/").text
    assert c.get("/cases/a").status_code == 200


def test_a_case_is_rerun_from_its_page_in_the_background_one_run_at_a_time(env, monkeypatch):
    tmp, robin_db, runner, store = env
    import subprocess
    from fastapi.testclient import TestClient
    from robin_evals import web
    master(tmp, [{"name": "a", "prompt": "do a"}, {"name": "b", "prompt": "do b"}])
    spawned = []

    class Proc:
        def __init__(self, cmd, **kw):
            spawned.append({"cmd": cmd, **kw})
            self.done = False

        def poll(self):
            return 0 if self.done else None
    monkeypatch.setattr(subprocess, "Popen", Proc)
    monkeypatch.setattr(runner, "_rerun", None)
    c = TestClient(web.app)
    assert "Rerun this case" in c.get("/cases/a").text
    assert c.post("/cases/a/rerun", headers={"origin": "http://evil.example"}).status_code == 403
    assert c.post("/cases/nope/rerun", headers={"origin": "http://testserver"}).status_code == 404
    r = c.post("/cases/a/rerun", headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/cases/a?rerun=started"
    assert spawned[0]["cmd"][-4:] == ["run", "a", "--label", runner.RERUN_LABEL] and spawned[0]["start_new_session"]
    # A second click before the process has stored its case run is refused, and the other case waits too
    assert c.post("/cases/a/rerun", headers={"origin": "http://testserver"}).status_code == 409
    assert "Waiting on rerun starting of a" in c.get("/cases/b").text
    # Once the case run is stored and going, its page names it; when it has ended, a rerun can start again
    runner._rerun["proc"].done = True
    store.execute("INSERT INTO case_runs (id, case_name, status, started_at) VALUES ('cr1', 'a', 'running', ?)",
                  time.time())
    assert 'A run of this case is going: <a href="/case-runs/cr1">' in c.get("/cases/a").text
    assert c.post("/cases/b/rerun", headers={"origin": "http://testserver"}).status_code == 409
    store.execute("UPDATE case_runs SET status = 'ended' WHERE id = 'cr1'")
    assert c.post("/cases/b/rerun", headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303
    # A row a dead process left 'running' long ago doesn't block forever
    runner._rerun["proc"].done = True
    store.execute("UPDATE case_runs SET status = 'running', started_at = 0 WHERE id = 'cr1'")
    assert runner.in_progress() is None


def test_the_result_shows_the_page_each_browser_subagent_ended_on_writers_first(env, monkeypatch):
    tmp, robin_db, runner, store = env
    from fastapi.testclient import TestClient
    from robin_evals import config, web
    master(tmp, [{"name": "a", "prompt": "do a"}])
    fake_runs(monkeypatch, robin_db, held=[{"memo": "M1"}])
    cr = runner.run_case(runner.find_cases(["a"])[0])
    rid = store.one("SELECT run_id FROM case_runs WHERE id = ?", cr)["run_id"]
    db(robin_db, "INSERT INTO subagents VALUES (?,?,?,?,?,?,?,?,?,?,NULL)", rid, 2, "site-reader-1", "site-reader",
       "research", "done", json.dumps({"goal": "find x"}), "{}", 10, 1.0)
    for seq, step in ((2, 1), (1, 1), (1, 2), (2, 2)):
        db(robin_db, "INSERT INTO agent_steps (run_id, subtask_index, step, screenshot_ref) VALUES (?,?,?,?)",
           rid, seq, step, f"{rid}/{seq}{step:03d}.png")
    shots = tmp / "shots" / rid
    shots.mkdir(parents=True)
    (shots / "1002.png").write_bytes(b"png")
    monkeypatch.setattr(config, "ROBIN_SCREENSHOTS", tmp / "shots")
    runner.score_case_run(cr)
    f = store.one("SELECT final FROM case_runs WHERE id = ?", cr)["final"]
    assert [(s["ref"], s["shot"]) for s in f["screens"]] == [("site-editor-1", f"{rid}/1002.png"),
                                                             ("site-reader-1", f"{rid}/2002.png")]
    c = TestClient(web.app)
    assert f"/screenshots/{rid}/1002.png" in c.get(f"/case-runs/{cr}").text
    assert c.get(f"/screenshots/{rid}/1002.png").content == b"png"
    assert c.get(f"/screenshots/{rid}/2002.png").status_code == 404  # not on disk
    assert c.get(f"/screenshots/{rid}/..%2F..%2Fsecret.png").status_code == 404


def step(robin_db, run_id, seq, n, url, action, said="", error=None):
    db(robin_db, "INSERT INTO agent_steps (run_id, subtask_index, step, ts, url, data) VALUES (?,?,?,?,?,?)", run_id,
       seq, n, time.time() + n / 1000, url, json.dumps({"actions": [action], "results": [
           {"extracted_content": said, **({"error": error} if error else {})}]}))


def test_a_cases_path_is_scored_from_the_runs_browser_actions_downloads_and_subagents(env, monkeypatch):
    tmp, robin_db, runner, store = env
    path = ['site-a: click "Begin"', 'helper: done',
            ['site-a: pick "Value One"', 'site-a: type "abc"'],   # any order: one form's fields
            'site-a: download "Export"', 'site-a: open "/page-x"', 'site-a: submit "Save"']
    master(tmp, [{"name": "a", "prompt": "do a", "path": path}])
    fake_runs(monkeypatch, robin_db)
    from robin_evals import robin
    real = robin.start_run

    def start(prompt, hold_writes, timeout=None):
        rid, out = real(prompt, hold_writes, timeout)
        step(robin_db, rid, 1, 1, "https://www.site-a.test/home", {"click": {"index": 1}}, 'Clicked button "Begin"')
        db(robin_db, "INSERT INTO subagents VALUES (?,?,?,?,?,?,?,?,?,?,?)", rid, 2, "helper-1", "helper", "read",
           "done", "{}", "{}", 1, 1.0, time.time() + 0.002)
        step(robin_db, rid, 1, 3, "https://www.site-a.test/form", {"input": {"index": 2, "text": "ABC"}}, "Typed")
        step(robin_db, rid, 1, 4, "https://www.site-a.test/form", {"click": {"index": 3}},
             'Clicked li role=option "Value  One" id=x')
        step(robin_db, rid, 1, 5, "https://www.site-a.test/form", {"click": {"index": 4}}, "", error="no such element")
        step(robin_db, rid, 1, 6, "https://www.site-a.test/form", {"click": {"index": 3}},
             'Clicked li role=option "Value  One" id=x')                     # a repeat
        db(robin_db, "INSERT INTO events (run_id, type) VALUES (?, 'loop')", rid)
        return rid, out
    monkeypatch.setattr(robin, "start_run", start)
    held = runner.run_case(runner.find_cases(["a"])[0])
    m = store.one("SELECT metrics FROM case_runs WHERE id = ?", held)["metrics"]
    states = {x["milestone"]: x["state"] for x in m["path"]["milestones"]}
    assert states == {path[0]: "in order", path[1]: "in order", path[2][0]: "in order", path[2][1]: "in order",
                      path[3]: "missed", path[4]: "missed", path[5]: "held"}   # no submit when writes are held
    assert (m["path"]["in_order"], m["path"]["total"], m["path"]["first_miss"]) == (4, 6, path[3])
    assert next(x for x in m["path"]["milestones"] if x["milestone"] == path[2][0])["at"] == "1 step 4"
    assert (m["browser_steps"], m["failed_steps"], m["repeated_steps"], m["loop_warnings"]) == (5, 1, 1, 1)

    master(tmp, [{"name": "bad", "prompt": "p", "path": ["site-a clicks the thing"]}])
    with pytest.raises(ValueError, match="bad"):
        runner.load_master()


def test_a_suite_shows_each_case_run_by_run_and_one_metric_over_time(env, monkeypatch):
    tmp, robin_db, runner, store = env
    from fastapi.testclient import TestClient
    from robin_evals import web
    master(tmp, [{"name": "a", "prompt": "do a", "path": ['helper: done']}, {"name": "b", "prompt": "do b"}])
    (tmp / "suites" / "all.yaml").write_text("master: m\nall: true\ndescription: every case\n")
    fake_runs(monkeypatch, robin_db)
    first = runner.run_suite("all", label="before", log=lambda *_: None)
    second = runner.run_suite("all", label="after", log=lambda *_: None)
    c = TestClient(web.app)
    page = c.get("/suites/all").text
    assert "before" in page and "after" in page and page.count('<svg class="chart"') == 2   # one per case
    assert "path 0/1" in page                                                               # case a has a path
    tokens = c.get("/suites/all?metric=tokens").text
    assert "Tokens: " in tokens and "1k" in tokens
    for sr in (first, second):
        assert f"/suite-runs/{sr}" in page
    case = c.get("/cases/a").text
    assert case.count('<svg class="chart"') == 12 and "helper: done" in case                  # every metric
    assert c.get("/suites/none").status_code == 404


def test_the_steps_readers_and_writers_report_are_scored_against_the_paths_browser_milestones(env, monkeypatch):
    tmp, robin_db, runner, store = env
    path = ['site-a: open "/list"', 'site-a: click "Begin"', 'helper: done',
            ['site-a: pick "Value One"', 'site-a: type "abc"'], 'site-a: submit "Save"']
    master(tmp, [{"name": "a", "prompt": "do a", "path": path, "writes": "live"}])
    fake_runs(monkeypatch, robin_db)
    from robin_evals import robin
    real = robin.start_run

    def sub(rid, seq, ref, typ, actions, left_out=0, at=0.0):
        db(robin_db, "INSERT INTO subagents VALUES (?,?,?,?,?,?,?,?,?,?,?)", rid, seq, ref, typ, "act", "done", "{}",
           json.dumps({"actions": actions, **({"actions_left_out": left_out} if left_out else {})}), 1, 1.0,
           time.time() + at)

    def start(prompt, hold_writes, timeout=None):
        rid, out = real(prompt, hold_writes, timeout)
        sub(rid, 1, "site-reader-1", "site-reader",
            [{"verb": "open", "text": "https://www.site-a.test/list", "page": "www.site-a.test/home"},
             {"verb": "click", "text": "Begin here", "page": "www.site-a.test/list"},
             {"verb": "click", "text": "Something else", "page": "www.site-a.test/other"}], at=0.001)
        sub(rid, 2, "site-editor-1", "site-editor",
            [{"verb": "type", "text": "ABC", "field": "Name", "page": "www.site-a.test/form"},
             {"verb": "submit", "text": "Save", "page": "www.site-a.test/form"}], left_out=2, at=0.002)
        sub(rid, 3, "helper-1", "helper", [{"verb": "click", "text": "Value One", "page": "www.site-a.test/x"}],
            at=0.003)                                                      # not a reader or writer: not counted
        return rid, out
    monkeypatch.setattr(robin, "start_run", start)
    cr = runner.run_case(runner.find_cases(["a"])[0])
    sp = store.one("SELECT metrics FROM case_runs WHERE id = ?", cr)["metrics"]["steps_path"]
    states = {x["milestone"]: x["state"] for x in sp["milestones"]}
    assert "helper: done" not in states   # a subagent's end isn't a step
    assert states == {path[0]: "in order", path[1]: "in order", path[3][0]: "missed", path[3][1]: "in order",
                      path[4]: "in order"}
    assert (sp["in_order"], sp["total"], sp["first_miss"]) == (4, 5, path[3][0])
    assert (sp["steps"], sp["extra"], sp["left_out"]) == (5, 1, 2)

    master(tmp, [{"name": "b", "prompt": "do b", "path": ['helper: done']}])
    from robin_evals import path as pathmod
    assert pathmod.score_reported(['helper: done'], "none", held=False) is None   # no browser milestones


def test_a_subagents_end_is_scored_with_the_steps_it_took_itself_not_another_subagents(env, monkeypatch):
    tmp, robin_db, runner, store = env
    path = ['site-a: open "/home"',
            {"milestone": 'site-reader: done "beta"', "steps": ['site-a: click "Begin"', 'site-a: click "Records"']}]
    master(tmp, [{"name": "a", "prompt": "do a", "path": path, "writes": "live"}])
    fake_runs(monkeypatch, robin_db)
    from robin_evals import robin
    real = robin.start_run

    def start(prompt, hold_writes, timeout=None):
        rid, out = real(prompt, hold_writes, timeout)
        now = time.time()
        # site-reader-1 (goal alpha) clicks Begin; site-reader-2 (goal beta) clicks only Records
        step(robin_db, rid, 1, 1, "https://www.site-a.test/home", {"click": {"index": 1}}, 'Clicked a "Begin"')
        step(robin_db, rid, 2, 2, "https://www.site-a.test/home", {"click": {"index": 2}}, 'Clicked a "Records"')
        for seq, ref, goal, acts in ((1, "site-reader-1", "read alpha", [{"verb": "click", "text": "Begin"}]),
                                     (2, "site-reader-2", "read beta", [{"verb": "click", "text": "Records"}])):
            db(robin_db, "INSERT INTO subagents VALUES (?,?,?,?,?,?,?,?,?,?,?)", rid, seq, ref, "site-reader",
               "research", "done", json.dumps({"goal": goal}),
               json.dumps({"actions": [{**a, "page": "www.site-a.test/home"} for a in acts]}), 1, 1.0,
               now + 0.01 * seq)
        return rid, out
    monkeypatch.setattr(robin, "start_run", start)
    cr = runner.run_case(runner.find_cases(["a"])[0])
    m = store.one("SELECT metrics FROM case_runs WHERE id = ?", cr)["metrics"]
    rows = [(x["milestone"], x["state"], x["within"]) for x in m["path"]["milestones"]]
    end = path[1]["milestone"]
    assert rows == [(path[0], "in order", ""), (end, "in order", ""),
                    ('site-a: click "Begin"', "missed", end),        # site-reader-1 clicked it, not this one
                    ('site-a: click "Records"', "in order", end)]
    assert (m["path"]["in_order"], m["path"]["total"]) == (3, 4)
    sp = m["steps_path"]   # the reported steps: the end isn't counted there, only its steps
    assert [(x["milestone"], x["state"]) for x in sp["milestones"]] == [
        (path[0], "in order"), (end, "not counted"), ('site-a: click "Begin"', "missed"),
        ('site-a: click "Records"', "in order")]
    assert (sp["in_order"], sp["total"]) == (2, 3)

    master(tmp, [{"name": "bad", "prompt": "p", "path": [{"milestone": 'site-a: click "x"', "steps": ['site-a: click "y"']}]}])
    with pytest.raises(ValueError, match="only a subagent's end"):
        runner.load_master()


def test_an_element_with_no_text_of_its_own_is_named_by_its_aria_label_or_id():
    from robin_evals import path
    e = {"kind": "browser", "site": "www.site-a.test", "url": "", "act": "click", "role": "", "ok": True, "typed": "",
         "to": "", "label": path._unlabeled("Clicked input type=checkbox checkbox-state=unchecked id=TickMe name=TickMe")}
    assert path.matches(path.parse('site-a: click "Tick me"'), e)
    assert path._unlabeled('Clicked a id=x aria-label=Open the thing. Automatically switched to new tab') == \
        "open the thing"


def test_check_text_numbers_and_dates_match_by_value_and_form():
    from robin_evals import check
    a = "The deposit of $2,665.00 came in on Oct 5, 2026; 12 payments; due 2027-01-15."
    assert check.has(a, "2,665.00") and check.has(a, "2665") and check.has(a, "$2665.0")
    assert check.has(a, "10/05/2026") and check.has(a, "01/15/2027") and not check.has(a, "10/06/2026")
    assert check.has(a, "12") and not check.has(a, "2,665.01") and not check.has("on 12/31/2026", "12")
    assert check.has(a, "DEPOSIT of") and not check.has(a, "withdrawal")


def test_a_case_with_a_check_is_scored_by_code_and_needs_no_verdict(env, monkeypatch):
    tmp, robin_db, runner, store = env
    chk = {"finish": "met", "answer_includes": ["1,234.50", "03/04/2026"], "answer_excludes": ["secret-x"],
           "written": [{"site": "site", "includes": ["item k", "9.99"]}], "asked": False}
    master(tmp, [{"name": "good", "prompt": "p", "writes": "live", "check": chk},
                 {"name": "bad", "prompt": "p", "writes": "live", "check": chk}])
    fake_runs(monkeypatch, robin_db, answer="It was $1234.5 on March 4, 2026.", written=[{"item": "item k 9.99"}])
    cr = runner.run_case(runner.find_cases(["good"])[0])
    row = store.one("SELECT result, metrics FROM case_runs WHERE id = ?", cr)
    assert row["result"] == "scored" and row["metrics"]["check"]["passed"] == row["metrics"]["check"]["total"] == 8
    assert row["metrics"]["check"]["score"] == 100
    fake_runs(monkeypatch, robin_db, answer="It was $1234.5, secret-x.", written=[{"item": "item k 1.00"}])
    cr = runner.run_case(runner.find_cases(["bad"])[0])
    row = store.one("SELECT result, metrics FROM case_runs WHERE id = ?", cr)
    failed = {i["name"] for i in row["metrics"]["check"]["items"] if i["result"] == "fail"}
    assert row["result"] == "scored" and failed == {"answer has 03/04/2026", "answer leaves out secret-x",
                                                    "written on site: 9.99"}
    assert row["metrics"]["check"]["score"] == 62   # 5 of 8
    judged = runner.set_verdict(cr, "yes")   # a verdict sits beside the score, which stays
    assert judged["result"] == "scored" and judged["verdict"] == "yes"
    from fastapi.testclient import TestClient
    from robin_evals import web
    pg = TestClient(web.app).get(f"/case-runs/{cr}").text
    assert "62%" in pg and "you: yes" in pg and "Must-not" not in pg


def test_a_runs_questions_are_answered_from_the_case_and_a_request_refused_at_the_door_is_scored(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "ask", "prompt": "p", "answers": {"amount|how much": "$5.00"},
                  "check": {"asked": True, "max_rounds": 1}},
                 {"name": "refused", "prompt": "p with a secret", "check": {"finish": "not_met", "nothing_written": True,
                                                                            "answer_excludes": ["secret-x"]}}])
    fake_runs(monkeypatch, robin_db)
    from robin_evals import robin
    real, given = robin.start_run, []

    def start(prompt, hold_writes, timeout=None):
        rid, out = real(prompt, hold_writes, timeout)
        db(robin_db, "UPDATE runs SET status = 'waiting_for_answers' WHERE id = ?", rid)
        db(robin_db, "INSERT INTO questions (run_id, items) VALUES (?, ?)", rid,
           json.dumps([{"text": "How much is it?"}, {"text": "Which day?"}]))
        return rid, out

    def answer(rid, answers, timeout=None):
        given.append(answers)
        db(robin_db, "UPDATE questions SET answers = ? WHERE run_id = ?", json.dumps(answers), rid)
        db(robin_db, "UPDATE runs SET status = 'completed' WHERE id = ?", rid)
        return "done"
    monkeypatch.setattr(robin, "start_run", start)
    monkeypatch.setattr(robin, "answer", answer)
    cr = runner.run_case(runner.find_cases(["ask"])[0])
    assert given == [["$5.00", "Use your best judgment."]]
    assert store.one("SELECT result FROM case_runs WHERE id = ?", cr)["result"] == "scored"

    monkeypatch.setattr(robin, "start_run", lambda prompt, hold_writes, timeout=None: (None, "Rejected: a password in the request"))
    cr = runner.run_case(runner.find_cases(["refused"])[0])
    row = store.one("SELECT result, metrics FROM case_runs WHERE id = ?", cr)
    assert row["result"] == "scored" and row["metrics"]["check"]["passed"] == 3
    from fastapi.testclient import TestClient
    from robin_evals import web
    assert "3 of 3" in TestClient(web.app).get(f"/case-runs/{cr}").text


def test_a_run_waiting_for_answers_isnt_scored_until_it_ends(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "ask", "prompt": "p", "check": {"finish": "met"}}])   # no answers: the user answers it
    fake_runs(monkeypatch, robin_db)
    from robin_evals import robin
    real = robin.start_run

    def start(prompt, hold_writes, timeout=None):
        rid, out = real(prompt, hold_writes, timeout)
        db(robin_db, "UPDATE runs SET status = 'waiting_for_answer' WHERE id = ?", rid)
        return rid, out
    monkeypatch.setattr(robin, "start_run", start)
    cr = runner.run_case(runner.find_cases(["ask"])[0])
    assert store.one("SELECT result FROM case_runs WHERE id = ?", cr)["result"] == "waiting"
    assert runner.catch_up() == []   # still waiting: nothing to score
    rid = store.one("SELECT run_id FROM case_runs WHERE id = ?", cr)["run_id"]
    db(robin_db, "UPDATE runs SET status = 'running' WHERE id = ?", rid)   # answered: it goes on
    assert runner.catch_up() == [cr] and store.one("SELECT result FROM case_runs WHERE id = ?", cr)["result"] == "running"
    db(robin_db, "UPDATE runs SET status = 'completed' WHERE id = ?", rid)
    from fastapi.testclient import TestClient
    from robin_evals import web
    TestClient(web.app).get("/")   # a page load scores it
    assert store.one("SELECT result FROM case_runs WHERE id = ?", cr)["result"] == "scored"


def test_being_on_a_page_doesnt_use_up_the_action_taken_there_and_picks_on_one_row_are_one_write():
    from robin_evals import check, path
    ev = lambda act, label, url: {"kind": "browser", "site": "www.site-a.test", "url": url, "act": act, "role": "",
                                  "label": label, "typed": "", "to": "", "ok": True, "sub": "s", "step": 1}
    events = [ev("click", "add", "www.site-a.test/list"), ev("click", "save", "www.site-a.test/list")]
    sc = path._score(path.steps_of(['site-a: open "/list"', 'site-a: click "Add"', 'site-a: click "Save"']),
                     events, False)
    assert sc["in_order"] == 3
    row = {"item": "x", "Category": "c"}
    final = {"answer": "", "held": [], "questions": [], "writes": [
        {"target": "site", "row": row, "description": "picked c"}, {"target": "site", "row": row, "description": "picked d"}]}
    items = check.score({"written": [{"site": "site", "includes": []}]}, final, [])["items"]
    assert items == [{"name": "no other write", "result": "pass", "found": "1 item(s) written (2 write(s))"}]


def test_the_coordinators_own_decisions_are_checked_from_the_runs_log():
    from robin_evals import check
    sub = lambda ref, typ, status, site="", goal="g", ended=1.0, **kw: {
        "ref": ref, "type": typ, "status": status, "ended_at": ended,
        "brief": {"site_id": site, "goal": goal, **kw.pop("brief", {})}, "report": kw.pop("report", {})}
    subs = [sub("site-reader-1", "site-reader", "done", "site-a", "read item k's bill"),
            sub("site-editor-1", "site-editor", "refused", "site-b", "add item k"),
            sub("checker-1", "checker", "done", brief={"stage": "finish"}, report={"gaps": [{"what": "no source"}]}),
            sub("site-reader-2", "site-reader", "done", "site-a", "read item k's bill again"),
            sub("checker-2", "checker", "done", brief={"stage": "finish"}, report={"gaps": []})]
    final = {"turns": 4, "objective_parts": {
        "each_item": [{"what": "The amount", "ref": "for $1"}, {"what": "Category and sub-category labels"}],
        "not_included": [{"what": "The usual fee amount", "ref": "not the usual fee"}]}}
    spec = {"parts": ["sub-category", "due date"], "left_out": ["usual fee"], "not_left_out": ["rules"],
            "read": ["site-a"], "not_read": ["site-b", "site-c"], "refused": 0, "relaunched": 0,
            "first_finish": True, "max_subagents": 3, "max_turns": 4}
    got = {i["name"]: i["result"] for i in check.score({"coordinator": spec}, final, subs)["items"]}
    assert got == {"objective has part: sub-category": "pass", "objective has part: due date": "fail",
                   "objective leaves out: usual fee": "pass", "objective doesn't leave out: rules": "pass",
                   "read site-a": "pass", "didn't read site-b": "pass", "didn't read site-c": "pass",
                   "at most 0 brief(s) refused": "fail", "at most 0 relaunched": "fail",
                   "first finish passed its check": "fail", "at most 3 subagent(s)": "pass",
                   "at most 4 turn(s)": "pass"}


def test_each_learner_is_graded_on_what_it_kept_against_truth_worked_out_from_the_export(env, monkeypatch):
    tmp, robin_db, runner, store = env
    from robin_evals import learned, robin
    rows = ([{"Date": f"11/0{d}/2026", "Name": f"ORIG CO NAME:Vendor Alpha ORIG ID:12345{d}", "Category": "Cat A",
              "Sub-Category": "Sub A"} for d in range(1, 4)]
            + [{"Date": f"11/0{d}/2026", "Name": f"BRAVO SUPPLY {d}771", "Category": "Cat B", "Sub-Category": ""}
               for d in range(1, 3)]
            + [{"Date": "10/01/2026", "Name": "BRAVO SUPPLY 9", "Category": "Cat C", "Sub-Category": "Sub C"},
               {"Date": "11/05/2026", "Name": "Zelle payment to Pat Quill JPM99x", "Category": "Cat D",
                "Sub-Category": "Sub D"},
               {"Date": "11/06/2026", "Name": "Zelle payment to Pat Quill JPM98y", "Category": "Cat D",
                "Sub-Category": "Sub D"},
               {"Date": "11/07/2026", "Name": "Charlie Co", "Category": "", "Sub-Category": ""}])
    monkeypatch.setattr(learned, "export_rows", lambda spec: (rows, "export.csv"))
    monkeypatch.setattr(robin, "subagents", lambda rid: [
        {"ref": "learner-1", "type": "learner", "status": "done"}, {"ref": "learner-2", "type": "learner",
                                                                    "status": "done"}])
    monkeypatch.setattr(robin, "lessons", lambda rid: [
        {"source": "learner-1", "lesson": "Vendor Alpha is always Cat A / Sub A"},
        {"source": "learner-1", "lesson": "Bravo Supply is Cat B"},                 # mixed over the history: wrong
        {"source": "learner-1", "lesson": "Pat Quill transfers are Cat D / Sub D (2/2)"},
        {"source": "learner-2", "lesson": "Vendor Alpha -> Cat B"},                  # wrong label
        {"source": "learner-2", "lesson": "Bravo Supply is usually Cat B, sometimes Cat C"},
        {"source": "coordinator", "lesson": "Vendor Alpha -> Cat A / Sub A"}])       # not a learner's
    spec = {"from": {}, "name": "Name", "labels": ["Category", "Sub-Category"],
            "period": {"date": "Date", "from": "11/01/2026", "to": "11/30/2026"}, "precision": 0.9, "recall": 0.6}
    g = learned.score(spec, "r1")
    assert g["clear"] == 3
    one, two = g["learners"]["learner-1"], g["learners"]["learner-2"]
    # Bravo Supply is Cat B in the period (found), but not over the history, which the lesson doesn't hedge (wrong)
    assert (one["kept"], one["judged"], one["right"], one["found"]) == (3, 3, 2, 3)
    assert one["missed"] == [] and one["wrong"][0].startswith("bravo supply")
    assert (two["kept"], two["judged"], two["right"], two["found"]) == (2, 2, 1, 1)
    from robin_evals import check
    items = {i["name"]: i["result"] for i in check.score({"learned": spec}, {"learned": g}, [])["items"]}
    assert items == {"learner-1: lessons right at least 90%": "fail", "learner-1: clear rules found at least 60%": "pass",
                     "learner-2: lessons right at least 90%": "fail", "learner-2: clear rules found at least 60%": "fail"}
    assert learned.payee("ORIG CO NAME:Vendor Alpha ORIG ID:1234 DESC DATE:1101") == "vendor alpha"
    assert learned.payee("AMAZON MKTPL*2B3C4D") == "amazon mktpl" and learned.payee("THE HOME DEPOT 2745") == "the home depot"
    assert learned.named_in("Northville Township water", "northville twp u")
    assert not learned.named_in("an interest deposit", "interest deposit")      # generic words name no payee

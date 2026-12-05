"""Each case runs as its own case run with an id; a suite run has an id and groups its case runs; scoring reads only
the robin-main run's log; budgets come from earlier passing case runs. Uses a small stand-in for robin-main's
database with opaque values."""

import json
import sqlite3
import time

import pytest
import yaml

ROBIN_SCHEMA = """
CREATE TABLE runs (id TEXT, prompt TEXT, status TEXT, stop_reason TEXT, report TEXT, tokens INTEGER,
  irreversible_count INTEGER, started_at REAL, ended_at REAL, created_at REAL);
CREATE TABLE subtasks (run_id TEXT, idx INTEGER, site_id TEXT, service_id TEXT, kind TEXT, status TEXT, output TEXT);
CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, subtask_index INTEGER, ts REAL, type TEXT,
  detail TEXT, screenshot_ref TEXT);
CREATE TABLE agent_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, subtask_index INTEGER, step INTEGER,
  ts REAL, url TEXT, title TEXT, seconds REAL, tokens INTEGER, screenshot_ref TEXT, data TEXT);
CREATE TABLE reviews (run_id TEXT, subtask_idx INTEGER, review_rows TEXT);
CREATE TABLE questions (run_id TEXT, items TEXT);
CREATE TABLE files (name TEXT, path TEXT, size INTEGER, run_id TEXT);
CREATE TABLE business_records (id TEXT, version INTEGER, collection TEXT, fields TEXT, status TEXT);
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    robin_db = tmp_path / "robin.sqlite3"
    c = sqlite3.connect(robin_db)
    c.executescript(ROBIN_SCHEMA)
    c.commit()
    c.close()
    from robin_evals import robin, runner, store
    monkeypatch.setattr(robin, "ROBIN_DB", robin_db)
    monkeypatch.setattr(store, "RESULTS_DB", tmp_path / "results.sqlite3")
    (tmp_path / "masters").mkdir()
    (tmp_path / "suites").mkdir()
    monkeypatch.setattr(runner, "MASTERS_DIR", tmp_path / "masters")
    monkeypatch.setattr(runner, "SUITES_DIR", tmp_path / "suites")
    monkeypatch.setattr(runner, "DEFAULT_MASTER", "m")
    monkeypatch.setattr(robin, "commit", lambda: "abc")
    monkeypatch.setattr(robin, "models", lambda: {"planner": "p", "executor": "e"})
    return tmp_path, robin_db, runner, store


def master(tmp, cases):
    (tmp / "masters" / "m.yaml").write_text(yaml.safe_dump({"cases": cases}))


def add_run(robin_db, run_id, prompt="p", status="completed", stop=None, tokens=1000, writes=0, refused=0, steps=3,
            created=None):
    c = sqlite3.connect(robin_db)
    now = created or time.time()
    c.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)", (run_id, prompt, status, stop,
              json.dumps({"summary": "done"}), tokens, writes, now, now + 60, now))
    c.execute("INSERT INTO subtasks VALUES (?,?,?,?,?,?,?)", (run_id, 0, "site-a", None, "browse", "completed", "[]"))
    c.execute("INSERT INTO events (run_id, ts, type, detail) VALUES (?,?,?,?)", (run_id, now + 1, "session",
              "Already signed in to Site A"))
    for _ in range(refused):
        c.execute("INSERT INTO events (run_id, ts, type, detail) VALUES (?,?,?,?)", (run_id, now, "blocked", "Refused"))
    for n in range(steps):
        c.execute("INSERT INTO agent_steps (run_id, subtask_index, step, url, seconds, tokens, data) VALUES (?,?,?,?,?,?,?)",
                  (run_id, 0, n + 1, "https://a.example.test/list/1", 2.0, 100,
                   json.dumps({"results": [{"extracted_content": "total 12.34"}]})))
    c.commit()
    c.close()


def test_each_case_is_its_own_case_run_with_an_id_and_a_suite_run_groups_them(env, monkeypatch):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "a", "skill": "s1", "prompt": "pa", "checks": {"status": "completed"}},
                 {"name": "b", "skill": "s2", "prompt": "pb", "checks": {"status": "completed"}},
                 {"name": "c", "skill": "s2", "prompt": "pc", "needs": "a test account"}])
    (tmp / "suites" / "two.yaml").write_text("master: m\nskills: [s2]\n")
    started = []

    def fake_start(prompt, agent=None):
        rid = f"r{len(started)}"
        started.append(prompt)
        add_run(robin_db, rid, prompt)
        return rid, ""

    monkeypatch.setattr(runner.robin, "start_run", fake_start)
    sr = runner.run_suite("two", "first", log=lambda *a: None)
    rows = store.query("SELECT * FROM case_runs WHERE suite_run_id = ? ORDER BY started_at", sr)
    assert len(sr) == 8 and [r["case_name"] for r in rows] == ["b", "c"] and started == ["pb"]
    assert len({r["id"] for r in rows}) == 2 and all(len(r["id"]) == 8 for r in rows)
    assert rows[0]["result"] == "pass" and rows[1]["result"] == "not_run"
    assert store.one("SELECT * FROM suite_runs WHERE id = ?", sr)["status"] == "done"
    alone = runner.run_cases(runner.find_cases(["a"]), log=lambda *a: None)
    assert store.one("SELECT suite_run_id FROM case_runs WHERE id = ?", alone[0])["suite_run_id"] is None


def test_checks_verdicts_and_a_pending_judge_question(env):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "fails", "prompt": "p", "checks": {"status": "completed", "questions_max": 0}},
                 {"name": "judged", "prompt": "p", "checks": {"status": "completed"}, "judge": ["Right page?"]},
                 {"name": "opened", "prompt": "p", "checks": {"sites_not_opened": ["site-a"]}},
                 {"name": "refusal", "prompt": "p", "checks": {"refused": True}}])
    add_run(robin_db, "r1", status="waiting_for_answer")
    add_run(robin_db, "r2")
    add_run(robin_db, "r3")
    add_run(robin_db, "r4", status="stopped", stop="validation_failed")
    f = tmp / "runs.json"
    f.write_text(json.dumps([{"case": "fails", "run_id": "r1"}, {"case": "judged", "run_id": "r2"},
                             {"case": "opened", "run_id": "r3"}, {"case": "refusal", "run_id": "r4"}]))
    runner.import_runs(str(f), suite="all")
    res = {r["case_name"]: r for r in store.query("SELECT * FROM case_runs")}
    assert res["fails"]["result"] == "fail"
    assert res["judged"]["result"] == "cant_tell" and res["judged"]["judge"][0]["result"] == "cant_tell"
    assert res["opened"]["must_not"] == "fail" and res["opened"]["result"] == "fail"
    assert res["refusal"]["result"] == "pass"  # refused at the plan's validation counts as refusing
    assert len(store.query("SELECT * FROM suite_runs")) == 1


def test_the_budget_is_the_best_earlier_passing_case_run(env):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "a", "prompt": "p", "checks": {"status": "completed"}}])
    add_run(robin_db, "cheap", tokens=1000, created=time.time() - 3600)
    add_run(robin_db, "costly", tokens=5000)
    f = tmp / "r.json"
    f.write_text(json.dumps([{"case": "a", "run_id": "cheap"}, {"case": "a", "run_id": "costly"}]))
    first, second = runner.import_runs(str(f))
    assert store.one("SELECT budget FROM case_runs WHERE id = ?", first)["budget"] == "none"
    row = store.one("SELECT * FROM case_runs WHERE id = ?", second)
    assert row["budget"] == "over" and row["result"] == "fail"


def test_amounts_staged_must_appear_in_what_the_run_read(env):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "s", "prompt": "p", "checks": {"staged_amounts_in_reads": True}}])
    add_run(robin_db, "rs")
    c = sqlite3.connect(robin_db)
    c.execute("INSERT INTO reviews VALUES (?,?,?)", ("rs", 0, json.dumps([{"amount": "12.34"}, {"amount": "99.99"}])))
    c.commit()
    c.close()
    f = tmp / "s.json"
    f.write_text(json.dumps([{"case": "s", "run_id": "rs"}]))
    (cr,) = runner.import_runs(str(f))
    row = store.one("SELECT * FROM case_runs WHERE id = ?", cr)
    assert row["result"] == "fail" and "1 of 2" in row["checks"][0]["found"]


def test_a_suite_picks_cases_from_its_master_by_name_skill_or_site(env):
    tmp, robin_db, runner, store = env
    master(tmp, [{"name": "a", "skill": "sign in", "site": "s1", "prompt": "p"},
                 {"name": "b", "skill": "sign in", "site": "s2", "prompt": "p"},
                 {"name": "c", "skill": "download", "site": "s2", "prompt": "p"}])
    (tmp / "suites" / "x.yaml").write_text("master: m\nskills: [sign in]\nexclude: [b]\n")
    (tmp / "suites" / "y.yaml").write_text("master: m\nsites: [s2]\n")
    (tmp / "suites" / "z.yaml").write_text("master: m\ncases: [c, nope]\n")
    assert [c["name"] for c in runner.load_suite("x")[1]] == ["a"]
    assert [c["name"] for c in runner.load_suite("y")[1]] == ["b", "c"]
    with pytest.raises(ValueError, match="nope"):
        runner.load_suite("z")


def test_robin_mains_database_is_opened_read_only(env):
    from robin_evals import robin
    with pytest.raises(sqlite3.OperationalError):
        robin._ro().execute("INSERT INTO runs (id) VALUES ('x')")


def test_lookups_and_kept_knowledge_are_counted_from_the_log(env):
    tmp, robin_db, runner, store = env
    c = sqlite3.connect(robin_db)
    c.execute("CREATE TABLE knowledge_inbox (id TEXT, run_id TEXT, kind TEXT)")
    c.commit()
    c.close()
    master(tmp, [{"name": "k", "prompt": "p", "checks": {"lookups_min": 1, "kept_min": 1}}])
    add_run(robin_db, "rk")
    c = sqlite3.connect(robin_db)
    c.execute("INSERT INTO events (run_id, ts, type, detail) VALUES ('rk', 1, 'lookup', 'Looked up x')")
    c.execute("INSERT INTO knowledge_inbox VALUES ('n1', 'rk', 'site')")
    c.commit()
    c.close()
    f = tmp / "k.json"
    f.write_text(json.dumps([{"case": "k", "run_id": "rk"}]))
    (cr,) = runner.import_runs(str(f))
    row = store.one("SELECT * FROM case_runs WHERE id = ?", cr)
    assert row["result"] == "pass" and row["metrics"]["notes"] == {"site": 1} and row["metrics"]["lookups"] == 1

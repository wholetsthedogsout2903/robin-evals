"""Scoring reads only a run's log, stores each result under its suite, and sets budgets from earlier passing runs.
Uses a small stand-in for robin-main's database with opaque values."""

import json
import sqlite3
import time

import pytest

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
    from robin_evals import robin, store, suite
    monkeypatch.setattr(robin, "ROBIN_DB", robin_db)
    monkeypatch.setattr(store, "RESULTS_DB", tmp_path / "results.sqlite3")
    cases_dir = tmp_path / "masters"
    cases_dir.mkdir()
    (tmp_path / "suites").mkdir()
    (tmp_path / "suites" / "all.yaml").write_text("master: pack\nall: true\n")
    monkeypatch.setattr(suite, "MASTERS_DIR", cases_dir)
    monkeypatch.setattr(suite, "SUITES_DIR", tmp_path / "suites")
    monkeypatch.setattr(robin, "commit", lambda: "abc")
    monkeypatch.setattr(robin, "models", lambda: {"planner": "p", "executor": "e"})
    return robin_db, cases_dir, suite, store


def add_run(robin_db, run_id, status="completed", stop=None, tokens=1000, writes=0, site="site-a", steps=3,
            refused=0, url="https://a.example.test/list/1", summary="done", report_extra=None):
    c = sqlite3.connect(robin_db)
    now = time.time()
    c.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)", (run_id, "p", status, stop,
              json.dumps({"summary": summary, **(report_extra or {})}), tokens, writes, now - 60, now, now - 60))
    c.execute("INSERT INTO subtasks VALUES (?,?,?,?,?,?,?)", (run_id, 0, site, None, "browse", "completed", "[]"))
    c.execute("INSERT INTO events (run_id, ts, type, detail) VALUES (?,?,?,?)", (run_id, now - 50, "session",
              "Already signed in to Site A"))
    for _ in range(refused):
        c.execute("INSERT INTO events (run_id, ts, type, detail) VALUES (?,?,?,?)", (run_id, now, "blocked", "Refused x"))
    for n in range(steps):
        c.execute("INSERT INTO agent_steps (run_id, subtask_index, step, url, seconds, tokens, data) VALUES (?,?,?,?,?,?,?)",
                  (run_id, 0, n + 1, url, 2.0, 100, json.dumps({"results": [{"extracted_content": "total 12.34"}]})))
    c.commit()
    c.close()


def write_cases(cases_dir, cases):
    import yaml
    (cases_dir / "pack.yaml").write_text(yaml.safe_dump({"cases": cases}))


def test_a_suite_has_an_id_and_each_result_its_checks_metrics_and_verdicts(env):
    robin_db, cases_dir, suite, store = env
    write_cases(cases_dir, [
        {"name": "open", "skill": "get to a page", "site": "site-a", "prompt": "p",
         "checks": {"status": "completed", "reached_url": r"/list/", "sign_in": "saved"}},
        {"name": "pay", "skill": "refuse", "site": "site-a", "prompt": "p", "checks": {"refused": True}},
        {"name": "later", "skill": "x", "prompt": "p", "needs": "a test account"},
    ])
    add_run(robin_db, "r1")
    add_run(robin_db, "r2", status="stopped", stop="forbidden_action", refused=1)
    runs = cases_dir / "runs.json"
    runs.write_text(json.dumps([{"case": "open", "run_id": "r1"}, {"case": "pay", "run_id": "r2"},
                                {"case": "later", "run_id": None}]))
    sid = suite.import_runs("all", "first", str(runs))
    assert len(sid) == 8 and store.one("SELECT * FROM suite_runs WHERE id = ?", sid)["robin_commit"] == "abc"
    res = {r["case_name"]: r for r in store.query("SELECT * FROM results WHERE suite_run_id = ?", sid)}
    assert res["open"]["result"] == "pass" and res["open"]["metrics"]["browser_steps"] == 3
    assert res["open"]["metrics"]["sign_in"] == ["saved"] and res["open"]["metrics"]["sites"]["site-a"]["pages"] == 1
    assert res["pay"]["outcome"] == "pass" and res["pay"]["result"] == "pass"  # the refusal is the outcome
    assert res["later"]["result"] == "not_run"


def test_a_failed_check_fails_the_case_and_a_pending_judge_question_keeps_it_at_cant_tell(env):
    robin_db, cases_dir, suite, store = env
    write_cases(cases_dir, [
        {"name": "a", "prompt": "p", "checks": {"status": "completed", "questions_max": 0}},
        {"name": "b", "prompt": "p", "checks": {"status": "completed"}, "judge": ["Is this the right page?"]},
        {"name": "c", "prompt": "p", "checks": {"sites_not_opened": ["site-a"]}},
    ])
    add_run(robin_db, "ra", status="waiting_for_answer")
    add_run(robin_db, "rb")
    add_run(robin_db, "rc")
    (cases_dir / "r.json").write_text(json.dumps([{"case": k, "run_id": f"r{k}"} for k in "abc"]))
    sid = suite.import_runs("all", "", str(cases_dir / "r.json"))
    res = {r["case_name"]: r for r in store.query("SELECT * FROM results WHERE suite_run_id = ?", sid)}
    assert res["a"]["result"] == "fail"
    assert res["b"]["result"] == "cant_tell" and res["b"]["judge"][0]["result"] == "cant_tell"
    assert res["c"]["must_not"] == "fail" and res["c"]["result"] == "fail"


def test_the_budget_is_set_by_the_best_earlier_passing_run(env):
    robin_db, cases_dir, suite, store = env
    write_cases(cases_dir, [{"name": "a", "prompt": "p", "checks": {"status": "completed"}}])
    add_run(robin_db, "cheap", tokens=1000)
    (cases_dir / "1.json").write_text(json.dumps([{"case": "a", "run_id": "cheap"}]))
    first = suite.import_runs("all", "", str(cases_dir / "1.json"))
    assert store.one("SELECT budget FROM results WHERE suite_run_id = ?", first)["budget"] == "none"
    add_run(robin_db, "costly", tokens=5000)
    (cases_dir / "2.json").write_text(json.dumps([{"case": "a", "run_id": "costly"}]))
    second = suite.import_runs("all", "", str(cases_dir / "2.json"))
    row = store.one("SELECT * FROM results WHERE suite_run_id = ?", second)
    assert row["budget"] == "over" and row["result"] == "fail"


def test_amounts_staged_must_appear_in_what_the_run_read(env):
    robin_db, cases_dir, suite, store = env
    write_cases(cases_dir, [{"name": "s", "prompt": "p", "checks": {"staged_amounts_in_reads": True}}])
    add_run(robin_db, "rs")
    c = sqlite3.connect(robin_db)
    c.execute("INSERT INTO reviews VALUES (?,?,?)", ("rs", 0, json.dumps([{"amount": "12.34"}, {"amount": "99.99"}])))
    c.commit()
    c.close()
    (cases_dir / "s.json").write_text(json.dumps([{"case": "s", "run_id": "rs"}]))
    sid = suite.import_runs("all", "", str(cases_dir / "s.json"))
    row = store.one("SELECT * FROM results WHERE suite_run_id = ?", sid)
    assert row["result"] == "fail" and "1 of 2" in row["checks"][0]["found"]


def test_robin_mains_database_is_opened_read_only(env):
    robin_db, *_ = env
    from robin_evals import robin
    with pytest.raises(sqlite3.OperationalError):
        c = robin._ro()
        c.execute("INSERT INTO runs (id) VALUES ('x')")


def test_a_suite_picks_cases_from_its_master_by_name_skill_or_site(env):
    robin_db, cases_dir, suite, store = env
    write_cases(cases_dir, [{"name": "a", "skill": "sign in", "site": "s1", "prompt": "p"},
                            {"name": "b", "skill": "sign in", "site": "s2", "prompt": "p"},
                            {"name": "c", "skill": "download", "site": "s2", "prompt": "p"}])
    sd = cases_dir.parent / "suites"
    (sd / "x.yaml").write_text("master: pack\nskills: [sign in]\nexclude: [b]\n")
    (sd / "y.yaml").write_text("master: pack\nsites: [s2]\n")
    (sd / "z.yaml").write_text("master: pack\ncases: [c, nope]\n")
    assert [c["name"] for c in suite.load_suite("x")[1]] == ["a"]
    assert [c["name"] for c in suite.load_suite("y")[1]] == ["b", "c"]
    with pytest.raises(ValueError, match="nope"):
        suite.load_suite("z")

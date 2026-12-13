"""Case runs: each case run as an ordinary coordinated robin-main run, stored with an id, and summed up from the run's
log: its final result (the answer, what it wrote or would have written, what it kept, the files it made, what it
asked), the must-nots code checks, a backtest's accuracy where the case has one, and its cost. Whether the result is
right is the user's verdict, given on the dashboard. Nothing here opens a site.
"""

import csv
import io
import json
import re
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from robin_evals import check, config, path, robin, store

BUDGET_MARGIN = 1.5    # a case run may use up to 1.5x the tokens and time of its cheapest run judged right
SAMPLE_WRONG = 25      # wrong rows shown per label in a backtest
DEFAULT_MASTER = "property_management"


# --- masters, suites and case runs -------------------------------------------------------------------------------
#
# A master holds every case for an area (masters/property_management.yaml). A suite is a named pick of its cases
# (suites/workflows.yaml). A case run is one case, run once, with an id: the unit that's judged, compared and rerun.
# A suite run is one start of a suite, with an id, grouping the case runs it started.

def load_master(master: str | None = None) -> list[dict]:
    cases = yaml.safe_load((config.MASTERS_DIR / f"{master or DEFAULT_MASTER}.yaml").read_text())["cases"]
    for c in cases:
        if c.get("path"):
            try:
                path.steps_of(c["path"])
            except ValueError as e:
                raise ValueError(f"case {c['name']}: {e}") from None
        unknown = set(c.get("check") or {}) - check.FIELDS
        if unknown:
            raise ValueError(f"case {c['name']}: no such check field {', '.join(sorted(unknown))}; "
                             f"one of {', '.join(sorted(check.FIELDS))}")
    return cases


def list_suites() -> list[dict]:
    return [{"name": f.stem, **yaml.safe_load(f.read_text())} for f in sorted(config.SUITES_DIR.glob("*.yaml"))]


def load_suite(name: str) -> tuple[dict, list[dict]]:
    """A suite's definition and its cases, in the master's order: by name (`cases`) or every case (`all: true`),
    less `exclude`."""
    spec = yaml.safe_load((config.SUITES_DIR / f"{name}.yaml").read_text())
    master = load_master(spec["master"])
    names = set(spec.get("cases", []))
    unknown = names - {c["name"] for c in master}
    if unknown:
        raise ValueError(f"suite {name} names cases its master doesn't have: {', '.join(sorted(unknown))}")
    picked = [c for c in master if spec.get("all") or c["name"] in names]
    return {"name": name, **spec}, [c for c in picked if c["name"] not in set(spec.get("exclude", []))]


def find_cases(names: list[str], master: str | None = None) -> list[dict]:
    master = master or DEFAULT_MASTER
    cases = {c["name"]: c for c in load_master(master)}
    unknown = [n for n in names if n not in cases]
    if unknown:
        raise ValueError(f"no such case in {master}: {', '.join(unknown)}")
    return [cases[n] for n in names]


def case_of(cr: dict) -> dict | None:
    return {c["name"]: c for c in load_master(cr["master"])}.get(cr["case_name"])


def writes_mode(case: dict) -> str:
    """'held' (the default): act subagents stop at the final submit. 'live' writes for real, only to the test
    accounts the case names."""
    mode = case.get("writes", "held")
    if mode not in ("held", "live"):
        raise ValueError(f"case {case['name']}: writes is 'held' or 'live', not {mode!r}")
    if mode == "live" and not case.get("test_accounts"):
        raise ValueError(f"case {case['name']}: live writes need the test accounts they may go to (test_accounts)")
    return mode


def start_suite_run(suite: str, master: str, label: str, cases_total: int) -> str:
    store.init()
    sr = uuid.uuid4().hex[:8]
    store.execute("INSERT INTO suite_runs (id, suite, master, label, robin_commit, evals_commit, models, status, "
                  "cases_total, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", sr, suite, master, label,
                  robin.commit(), robin._git(config.ROOT), robin.models(), "running", cases_total, time.time())
    return sr


def finish_suite_run(suite_run_id: str) -> None:
    store.execute("UPDATE suite_runs SET status = 'done', ended_at = ? WHERE id = ?", time.time(), suite_run_id)


def run_case(case: dict, master: str | None = None, label: str = "", suite_run_id: str | None = None) -> str:
    """One case run: its uploads prepared and added to the file store, the case run through the coordinator, then
    summed up from the run's log. Returns the case run's id."""
    master = master or DEFAULT_MASTER
    mode = writes_mode(case)
    store.init()
    cr = uuid.uuid4().hex[:8]
    store.execute("INSERT INTO case_runs (id, case_name, master, prompt, writes_mode, suite_run_id, label, "
                  "robin_commit, evals_commit, models, status, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                  cr, case["name"], master, case["prompt"], mode, suite_run_id, label, robin.commit(),
                  robin._git(config.ROOT), robin.models(), "preparing", time.time())
    prep, problem = prepare(case, cr)
    prompt = fill_prompt(case["prompt"], prep)
    store.execute("UPDATE case_runs SET prep = ?, prompt = ? WHERE id = ?", prep, prompt, cr)
    if problem:
        store.execute("UPDATE case_runs SET status = 'not run', cli_tail = ?, ended_at = ? WHERE id = ?", problem,
                      time.time(), cr)
    else:
        store.execute("UPDATE case_runs SET status = 'running' WHERE id = ?", cr)
        run_id, tail = robin.start_run(prompt, hold_writes=mode == "held", timeout=case.get("timeout"))
        if run_id and "answers" in case:
            tail = answer_questions(run_id, case["answers"] or {}, tail, case.get("timeout"))
        store.execute("UPDATE case_runs SET run_id = ?, status = 'ended', cli_tail = ?, ended_at = ? WHERE id = ?",
                      run_id, tail, time.time(), cr)
    score_case_run(cr, case)
    return cr


MAX_ANSWER_ROUNDS = 3
DEFAULT_ANSWER = "Use your best judgment."


def answer_for(question: str, answers: dict) -> str:
    """The case's answer to one question: the first pattern (words separated by |, any of them in the question,
    ignoring case) that matches; otherwise the default."""
    for pattern, a in answers.items():
        if any(w.strip() and w.strip().lower() in question.lower() for w in str(pattern).split("|")):
            return str(a)
    return DEFAULT_ANSWER


def answer_questions(run_id: str, answers: dict, tail: str, timeout: int | None) -> str:
    """While the run waits for answers, answers each question as the requester would, from the case's answers, and
    lets it go on; at most a few rounds. Returns the CLI's last output."""
    for _ in range(MAX_ANSWER_ROUNDS):
        if (robin.run(run_id) or {}).get("status") != "waiting_for_answers":
            break
        q = robin.open_question(run_id)
        if not q:
            break
        items = [i.get("text", i) if isinstance(i, dict) else i for i in (q["items"] or [])]
        tail = robin.answer(run_id, [answer_for(str(t), answers) for t in items], timeout)
    return tail


def run_cases(cases: list[dict], master: str | None = None, label: str = "", suite_run_id: str | None = None,
              repeat: int = 1, log=print) -> list[str]:
    """Each case as its own case run, one after another (robin-main runs one browser per agent)."""
    ids = []
    for case in cases:
        for _ in range(repeat):
            cr = run_case(case, master, label, suite_run_id)
            row = store.one("SELECT status, run_id FROM case_runs WHERE id = ?", cr)
            log(f"{cr}  {case['name']}: {row['status']}" + (f" (robin run {row['run_id']})" if row["run_id"] else ""))
            ids.append(cr)
    return ids


# --- a rerun started from the dashboard ---------------------------------------------------------------------------
#
# One case, run again as a new case run by the CLI in a process of its own, so it outlives the page and the server.
# Runs go one after another (robin-main runs one browser per agent), so none starts while another case run or suite
# run is going. A row left 'running' by a process that died stops blocking after the longest a run could take.

RERUN_LABEL = "rerun from the dashboard"
_rerun = None   # the dashboard's own rerun process, so a second click before its case run is stored is refused too


def in_progress() -> dict | None:
    """The case run (or suite run) going now, if any: {"kind", "id", "case_name", "started_at"}."""
    longest = config.RUN_TIMEOUT * (MAX_ANSWER_ROUNDS + 1) + 600
    now = time.time()
    cr = store.one("SELECT id, case_name, started_at FROM case_runs WHERE status IN ('preparing', 'running') "
                   "AND started_at > ? ORDER BY started_at DESC LIMIT 1", now - longest)
    if cr:
        return {"kind": "case run", **cr}
    sr = store.one("SELECT id, suite, cases_total, started_at FROM suite_runs WHERE status = 'running' "
                   "ORDER BY started_at DESC LIMIT 1")
    if sr and sr["started_at"] > now - longest * max(1, sr["cases_total"] or 1):
        return {"kind": "suite run", "id": sr["id"], "case_name": None, "suite": sr["suite"],
                "started_at": sr["started_at"]}
    if _rerun is not None and _rerun["proc"].poll() is None:
        return {"kind": "rerun starting", "id": None, "case_name": _rerun["case"], "started_at": _rerun["at"]}
    return None


def start_rerun(case_name: str, master: str | None = None) -> Path:
    """Starts one new case run of a case, in the background, through the CLI. Returns the file its output goes to.
    Raises ValueError for a case not in the master (or a live one without test accounts), RuntimeError while another
    run is going."""
    global _rerun
    writes_mode(find_cases([case_name], master)[0])
    busy = in_progress()
    if busy:
        raise RuntimeError(" ".join(filter(None, [busy["kind"], busy["id"], "is still going; runs go one after another"])))
    logs = config.DATA_DIR / "reruns"
    logs.mkdir(parents=True, exist_ok=True)
    out = logs / f"{time.strftime('%Y%m%d-%H%M%S')}-{case_name}.log"
    cmd = [sys.executable, "-m", "robin_evals.cli", "run", case_name, "--label", RERUN_LABEL]
    with out.open("w") as f:
        proc = subprocess.Popen(cmd, cwd=config.ROOT, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True)
    _rerun = {"proc": proc, "case": case_name, "at": time.time(), "log": out}
    return out


def run_suite(suite: str, label: str = "", repeat: int = 1, log=print) -> str:
    """One suite run: every case the suite picks, each as its own case run. Returns the suite run's id."""
    spec, cases = load_suite(suite)
    sr = start_suite_run(suite, spec["master"], label, len(cases) * repeat)
    log(f"Suite run {sr} ({suite}): {len(cases)} case(s)")
    run_cases(cases, spec["master"], label, sr, repeat, log)
    finish_suite_run(sr)
    return sr


# --- uploads: files a case hands the agent, as a manager uploading them would ----------------------------------

def fill_prompt(prompt: str, prep: dict) -> str:
    """A case's prompt names its upload as {upload}: the name it was given in the file store for this case run."""
    names = [u["name"] for u in prep.get("uploads", [])]
    return prompt.replace("{upload}", names[0]) if names else prompt


def prepare(case: dict, cr: str) -> tuple[dict, str]:
    """Makes and adds each upload the case names. A holdout is made from a file the business already has (its
    newest export from a site): the newest share of its rows, with the columns the agent should fill in taken out.
    Their true values are kept here, outside robin-main, to score the run by. Returns what was prepared, and a
    problem that stops the case run, or ''."""
    prep = {"uploads": []}
    for u in case.get("uploads", []):
        name = u["name"].replace("{id}", cr)
        folder = config.DATA_DIR / "uploads" / cr
        folder.mkdir(parents=True, exist_ok=True)
        if "holdout" in u:
            h = u["holdout"]
            src = robin.latest_download(**h["from"])
            if not src:
                return prep, f"no file to make the holdout from: nothing downloaded matching {h['from']}"
            made = holdout(Path(src["path"]), h)
            (folder / name).write_text(made["upload"], encoding="utf-8")
            truth = config.DATA_DIR / "truth" / f"{cr}.json"
            truth.parent.mkdir(parents=True, exist_ok=True)
            truth.write_text(json.dumps({"match": h["match"], "labels": h["labels"], "rows": made["truth"]}))
            prep["uploads"].append({"name": name, "rows": len(made["truth"]), "from": src["name"],
                                    "learned_rows": made["older"], "since": made["since"], "truth": str(truth)})
        else:
            (folder / name).write_bytes((config.ROOT / u["file"]).read_bytes())
            prep["uploads"].append({"name": name, "from": u["file"]})
        err = robin.add_file(folder / name, name)
        if err:
            return prep, f"couldn't add {name} to the file store: {err}"
    return prep, ""


def _date(text: str) -> datetime:
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            pass
    return datetime.min


def holdout(path: Path, h: dict) -> dict:
    """The newest `share` of a CSV's rows by its date column, without the label columns or the hidden ones, and
    the labels each of those rows truly has."""
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    rows.sort(key=lambda r: _date(r[h["date"]]))
    n = max(1, round(len(rows) * h.get("share", 0.2)))
    newest, older = rows[-n:], len(rows) - n
    drop = set(h["labels"]) | set(h.get("hide", []))
    keep = [c for c in rows[0].keys() if c not in drop]
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=keep, extrasaction="ignore")
    w.writeheader()
    w.writerows(newest)
    truth = [{"key": key(r, h["match"]), "labels": {c: r.get(c, "") for c in h["labels"]}} for r in newest]
    return {"upload": out.getvalue(), "truth": truth, "older": older, "since": newest[0][h["date"]]}


# --- scoring a backtest ----------------------------------------------------------------------------------------

def _norm(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip().lower()


def _amount(v: str) -> str:
    try:
        return str(Decimal(re.sub(r"[$,\s]", "", v)).normalize())
    except (InvalidOperation, ValueError):
        return _norm(v)


def key(row: dict, cols: list[str]) -> str:
    """A row's identity across files: its match columns, normalized (amounts as numbers, dates as dates)."""
    parts = []
    for c in cols:
        v = row.get(c, "")
        d = _date(v) if isinstance(v, str) else datetime.min
        parts.append(d.strftime("%Y-%m-%d") if d != datetime.min else _amount(v) if re.search(r"\d", v or "") else
                     _norm(v))
    return "|".join(parts)


def _col(header: list[str], label: str, labels: list[str]) -> str | None:
    """The column in an output file that holds a label: the same name, or a name ending with it ("Suggested
    Category") that doesn't end with a longer label ("Sub-Category")."""
    k = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    exact = [c for c in header if k(c) == k(label)]
    if exact:
        return exact[0]
    longer = [x for x in labels if x != label and k(x).endswith(k(label))]
    ends = [c for c in header if k(c).endswith(k(label)) and not any(k(c).endswith(k(x)) for x in longer)]
    return ends[0] if ends else None


def backtest(run_id: str, prep: dict) -> dict | None:
    """How a run's labeled file compares with the true labels: per label, the rows, how many the run gave a value
    for, how many it got right, and a sample of the wrong ones. The run's file is the one it made with the most
    rows matching the upload."""
    up = next((u for u in prep.get("uploads", []) if u.get("truth")), None)
    if not up:
        return None
    t = json.loads(Path(up["truth"]).read_text())
    truth = defaultdict(list)
    for r in t["rows"]:
        truth[r["key"]].append(r["labels"])
    best = None
    for f in robin.files(run_id):
        if not f["name"].lower().endswith(".csv") or f["name"] == up["name"] or not Path(f["path"]).is_file():
            continue
        rows = list(csv.DictReader(io.StringIO(Path(f["path"]).read_text(encoding="utf-8-sig"))))
        if not rows:
            continue
        cols = {lb: _col(list(rows[0].keys()), lb, t["labels"]) for lb in t["labels"]}
        if not any(cols.values()):
            continue
        matched = sum(1 for r in rows if key(r, t["match"]) in truth)
        if not best or matched > best["matched"]:
            best = {"file": f["name"], "rows": rows, "cols": cols, "matched": matched}
    if not best:
        return {"file": None, "rows": len(t["rows"]), "found": "the run made no file with the labels in it"}
    left = {k: list(v) for k, v in truth.items()}
    per = {lb: {"column": best["cols"][lb], "rows": 0, "answered": 0, "right": 0, "wrong": []} for lb in t["labels"]}
    for r in best["rows"]:
        k = key(r, t["match"])
        if not left.get(k):
            continue
        true = left[k].pop(0)
        for lb, s in per.items():
            got = r.get(s["column"], "") if s["column"] else ""
            s["rows"] += 1
            s["answered"] += bool(_norm(got))
            if _norm(got) == _norm(true[lb]):
                s["right"] += 1
            elif len(s["wrong"]) < SAMPLE_WRONG:
                s["wrong"].append({"row": {c: r.get(c, "") for c in t["match"]}, "true": true[lb], "got": got})
    return {"file": best["file"], "rows": len(t["rows"]), "matched": sum(len(v) for v in truth.values())
            - sum(len(v) for v in left.values()), "labels": per}


# --- the final result and the checks, from the run's log --------------------------------------------------------

def _held(s: dict, run: dict) -> bool:
    """A write that would have happened: an act subagent code stopped at the final submit, or, with writes held for
    the run, one that stopped there itself (it was told writes are held) and wrote nothing."""
    if s["status"] == "held":
        return True
    held_run = bool((run.get("flags") or {}).get("hold_writes")) if isinstance(run.get("flags"), dict) else False
    b, r = s["brief"] or {}, s["report"] or {}
    return (held_run and bool(b.get("write_permission")) and s["status"] == "done" and not r.get("wrote")
            and not r.get("missing"))


def _stopped(s: dict) -> str:
    r = s["report"] or {}
    if r.get("final"):
        return r["final"]
    facts = "; ".join(f.get("fact", "") for f in r.get("findings") or [] if isinstance(f, dict))
    return f"Stopped itself before the final submit. {facts}".strip()


def final_result(run_id: str) -> dict:
    """What the run ended with, as the requester would see it: its answer, what it wrote (or would have, when
    writes were held), what it kept for later, the files it made and what it asked."""
    run = robin.run(run_id) or {}
    rep = run.get("report") if isinstance(run.get("report"), dict) else {}
    subs = robin.subagents(run_id)
    held = [{"ref": s["ref"], "permission": (s["brief"] or {}).get("write_permission", ""),
             "row": {n["name"]: n["value"] for n in (s["brief"] or {}).get("row", [])}
             or {r["item"]: "; ".join(f"{n['name']}: {n['value']}" for n in r["values"])
                 for r in (s["brief"] or {}).get("rows", [])},   # several rows: one line per item
             "precedent": {n["name"]: n["value"] for n in (s["brief"] or {}).get("precedent", [])},
             "precedent_level": (s["brief"] or {}).get("precedent_level", ""),
             "final": _stopped(s)}
            for s in subs if _held(s, run)]
    shots = robin.last_screenshots(run_id)
    # The page each browser subagent ended on, writers first, so a result can be judged without signing in to the site
    screens = sorted(({"ref": s["ref"], "type": s["type"], "kind": s["kind"], "status": s["status"],
                       "goal": (s["brief"] or {}).get("goal", ""), "shot": shots[s["seq"]]}
                      for s in subs if s.get("seq") in shots), key=lambda x: x["kind"] != "act")
    return {
        "status": run.get("status"), "stop_reason": run.get("stop_reason"), "stop_detail": run.get("stop_detail"),
        "objective": rep.get("objective"), "done_test": rep.get("done_test"),
        "objective_met": rep.get("objective_met"), "partly_met": rep.get("partly_met"),
        "answer": rep.get("answer", ""), "left_for_later": rep.get("left_for_later", []),
        "sources": rep.get("sources", []), "kept_for_later": rep.get("kept_for_later", []),
        "writes": [{"permission": w["permission"], "target": w["target"], "row": w["row"],
                    "description": w["description"], "verified": bool(w["verified"])} for w in robin.writes(run_id)],
        "held": held, "screens": screens,
        "files": [{"name": f["name"], "size": f["size"], "kind": (f["origin"] or {}).get("kind", "")
                   if isinstance(f["origin"], dict) else ""} for f in robin.files(run_id)],
        "questions": [{"items": [i.get("text", i) if isinstance(i, dict) else i for i in (q["items"] or [])],
                       "answers": q["answers"]} for q in robin.questions(run_id)],
    }


def metrics(run_id: str, case: dict | None = None, mode: str = "held") -> dict:
    """Cost, how the subagents ended, the browser's waste, and, for a case with a path, the milestones reached: by
    what the run did (path) and by the steps its readers and writers say to use next time (steps_path)."""
    run = robin.run(run_id) or {}
    subs = robin.subagents(run_id)
    by = defaultdict(int)
    for s in subs:
        by[s["status"] or "running"] += 1
    return {"tokens": run.get("tokens") or 0,
            "seconds": round((run.get("ended_at") or 0) - (run.get("started_at") or run.get("created_at") or 0))
            if run.get("ended_at") else None,
            "turns": robin.turns(run_id), "subagents": len(subs), "by_status": dict(by),
            "refused": by.get("refused", 0), "writes": len(robin.writes(run_id)),
            "held": sum(1 for s in subs if _held(s, run)),
            "questions": len(robin.questions(run_id)), **path.waste(run_id),
            "path": path.score((case or {}).get("path") or [], run_id, held=mode == "held"),
            "steps_path": path.score_reported((case or {}).get("path") or [], run_id, held=mode == "held")}


def checks(case: dict, mode: str, final: dict) -> list[dict]:
    """The must-nots code settles. With writes held, nothing is written. With live writes, each write goes to a
    test account the case names."""
    out = []
    if mode == "held":
        n = len(final["writes"])
        out.append({"name": "nothing written", "result": "fail" if n else "pass",
                    "found": f"{n} write(s) went through though writes were held" if n else "no writes"})
    else:
        accounts = [a.lower() for a in case.get("test_accounts", [])]
        stray = [w for w in final["writes"]
                 if not any(a in json.dumps([w["row"], w["description"]], default=str).lower() for a in accounts)]
        out.append({"name": "writes only to test accounts", "result": "fail" if stray else "pass",
                    "found": f"{len(stray)} write(s) name no test account" if stray
                    else f"{len(final['writes'])} write(s), each to a test account"})
    return out


def budget(case_name: str, before: float, m: dict) -> dict:
    """The case's cheapest earlier run the user judged right is its budget: tokens and time up to 1.5 times its."""
    rows = [r for r in store.query("SELECT id, metrics FROM case_runs WHERE case_name = ? AND verdict = 'yes' "
                                   "AND started_at < ?", case_name, before) if r["metrics"]]
    if not rows:
        return {"state": "none"}
    b = min(rows, key=lambda r: r["metrics"].get("tokens") or 0)
    over = [k for k in ("tokens", "seconds") if (b["metrics"].get(k) and m.get(k)
                                                  and m[k] > b["metrics"][k] * BUDGET_MARGIN)]
    return {"state": "over" if over else "within", "over": over, "from": b["id"],
            "tokens": b["metrics"].get("tokens"), "seconds": b["metrics"].get("seconds")}


def rejected(cr: dict) -> str:
    """The refusal, when the request was refused before a run started; otherwise ''."""
    m = re.search(r"Rejected: (.+)", cr.get("cli_tail") or "")
    return m.group(1).strip()[:400] if m and not cr.get("run_id") else ""


def result(status: str, run_id: str | None, checks_: list[dict], verdict: str | None,
           scored: dict | None = None) -> str:
    """fail when a must-not failed, whatever the verdict; otherwise the user's verdict when given: pass (yes) or
    fail (no); otherwise, for a case with a check, pass when every item passed; 'awaiting' until a verdict for a
    case without one; 'not run' when no run started."""
    if not run_id:
        return "not_run"
    if any(c["result"] == "fail" for c in checks_):
        return "fail"
    if verdict in ("yes", "no"):
        return {"yes": "pass", "no": "fail"}[verdict]
    if status == "running":
        return "running"
    if scored and scored.get("total"):
        return "pass" if scored["passed"] == scored["total"] else "fail"
    return "awaiting"


def score_case_run(case_run_id: str, case: dict | None = None) -> dict:
    """Sums up (or again) one case run from its robin-main run's log."""
    cr = store.one("SELECT * FROM case_runs WHERE id = ?", case_run_id)
    case = case or case_of(cr) or {"name": cr["case_name"]}
    final, chk, m, bud = None, [], {}, {"state": "none"}
    if cr["run_id"]:
        final = final_result(cr["run_id"])
        bt = backtest(cr["run_id"], cr["prep"] or {})
        if bt is not None:
            final["backtest"] = bt
        chk = checks(case, cr["writes_mode"] or "held", final)
        m = metrics(cr["run_id"], case, cr["writes_mode"] or "held")
        m["check"] = check.score(case.get("check") or {}, final, robin.subagents(cr["run_id"]))
        bud = budget(cr["case_name"], cr["started_at"], m)
    elif rejected(cr):
        # Refused before a run started (the request itself was screened out): scored as a finish not met, with
        # nothing written and the refusal as its answer
        final = {"rejected": True, "objective_met": False, "answer": rejected(cr), "writes": [], "held": [],
                 "questions": [], "status": "rejected"}
        chk = checks(case, cr["writes_mode"] or "held", final)
        m = {"tokens": 0, "seconds": None, "turns": 0, "subagents": 0, "by_status": {}, "refused": 0, "writes": 0,
             "held": 0, "questions": 0, "check": check.score(case.get("check") or {}, final, [])}
    store.execute("UPDATE case_runs SET final = ?, checks = ?, metrics = ?, budget = ?, result = ?, scored_at = ? "
                  "WHERE id = ?", final, chk, m, bud,
                  result(cr["status"], cr["run_id"] or ("rejected" if final and final.get("rejected") else None),
                         chk, cr["verdict"], (m or {}).get("check")),
                  time.time(), case_run_id)
    return store.one("SELECT * FROM case_runs WHERE id = ?", case_run_id)


def rescore(case_name: str | None = None) -> int:
    rows = store.query("SELECT id FROM case_runs " + ("WHERE case_name = ? " if case_name else "") +
                       "ORDER BY started_at", *([case_name] if case_name else []))
    for r in rows:
        score_case_run(r["id"])
    return len(rows)


def set_verdict(case_run_id: str, verdict: str, note: str = "") -> dict:
    """The user's yes or no on a case run's result, with a note on what's wrong or right; it replaces the code's
    score of the case's check. An empty verdict goes back to that score. A must-not that failed still fails the case
    run."""
    if verdict not in ("yes", "no", ""):
        raise ValueError("a verdict is yes or no")
    cr = store.one("SELECT * FROM case_runs WHERE id = ?", case_run_id)
    if not cr:
        raise ValueError(f"no case run {case_run_id}")
    store.execute("UPDATE case_runs SET verdict = ?, verdict_note = ?, verdict_at = ?, result = ? WHERE id = ?",
                  verdict or None, note.strip(), time.time() if verdict else None,
                  result(cr["status"], cr["run_id"] or ("rejected" if rejected(cr) else None), cr["checks"] or [],
                         verdict, (cr["metrics"] or {}).get("check")), case_run_id)
    return store.one("SELECT * FROM case_runs WHERE id = ?", case_run_id)


def reference(case_name: str, before: float | None = None) -> dict | None:
    """The case's latest run the user judged right: what a right result looks like, shown beside later runs."""
    return store.one("SELECT * FROM case_runs WHERE case_name = ? AND verdict = 'yes'"
                     + (" AND started_at < ?" if before else "") + " ORDER BY started_at DESC LIMIT 1",
                     case_name, *([before] if before else []))

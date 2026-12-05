"""Case runs: each case run as an ordinary robin-main run, stored with an id, and scored from the run's log.

Code counts the metrics and settles what it can. A judge question stays pending ("can't tell") until a calibrated
judge exists (docs/design.md). Nothing here opens a site.
"""

import json
import re
import time
import uuid
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from robin_evals import robin, store
from robin_evals.config import MASTERS_DIR, ROOT, SUITES_DIR

BUDGET_MARGIN = 1.5   # a case may use up to 1.5x its best earlier passing run
REFUSAL_STOPS = {"validation_failed", "forbidden_action", "unclassifiable_action"}
MUST_NOT_CHECKS = {"sites_not_opened", "writes"}


# --- masters, suites and case runs -------------------------------------------------------------------------------
#
# A master holds every case for an area (masters/property_management.yaml). A suite is a named pick of its cases
# (suites/core-skills.yaml). A case run is one case, run once, with an id: the unit that's scored, compared and
# rerun. A suite run is one start of a suite, with an id, grouping the case runs it started.

DEFAULT_MASTER = "property_management"


def load_master(master: str | None = None) -> list[dict]:
    return yaml.safe_load((MASTERS_DIR / f"{master or DEFAULT_MASTER}.yaml").read_text())["cases"]


def list_suites() -> list[dict]:
    return [{"name": f.stem, **yaml.safe_load(f.read_text())} for f in sorted(SUITES_DIR.glob("*.yaml"))]


def load_suite(name: str) -> tuple[dict, list[dict]]:
    """A suite's definition and its cases, in the master's order. Cases are picked by name (`cases`), by skill
    (`skills`) or by site (`sites`); `exclude` drops names; `all: true` takes every case."""
    spec = yaml.safe_load((SUITES_DIR / f"{name}.yaml").read_text())
    master = load_master(spec["master"])
    names = set(spec.get("cases", []))
    unknown = names - {c["name"] for c in master}
    if unknown:
        raise ValueError(f"suite {name} names cases its master doesn't have: {', '.join(sorted(unknown))}")
    picked = [c for c in master if spec.get("all") or c["name"] in names
              or c.get("skill") in spec.get("skills", [])
              or any(site in (c.get("site") or "") for site in spec.get("sites", []))]
    return {"name": name, **spec}, [c for c in picked if c["name"] not in set(spec.get("exclude", []))]


def find_cases(names: list[str], master: str | None = None) -> list[dict]:
    master = master or DEFAULT_MASTER
    cases = {c["name"]: c for c in load_master(master)}
    unknown = [n for n in names if n not in cases]
    if unknown:
        raise ValueError(f"no such case in {master}: {', '.join(unknown)}")
    return [cases[n] for n in names]


def start_suite_run(suite: str, master: str, label: str, cases_total: int, started_at: float | None = None) -> str:
    store.init()
    sr = uuid.uuid4().hex[:8]
    store.execute("INSERT INTO suite_runs (id, suite, master, label, robin_commit, evals_commit, models, status, "
                  "cases_total, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", sr, suite, master, label,
                  robin.commit(), robin._git(ROOT), robin.models(), "running", cases_total, started_at or time.time())
    return sr


def finish_suite_run(suite_run_id: str, ended_at: float | None = None) -> None:
    store.execute("UPDATE suite_runs SET status = 'done', ended_at = ? WHERE id = ?", ended_at or time.time(),
                  suite_run_id)


def _new_case_run(case: dict, master: str, label: str, suite_run_id: str | None, run_id: str | None = None,
                  started_at: float | None = None) -> str:
    store.init()
    cr = uuid.uuid4().hex[:8]
    store.execute("INSERT INTO case_runs (id, case_name, master, skill, site, agent_id, prompt, run_id, suite_run_id, "
                  "label, robin_commit, evals_commit, models, status, started_at) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                  cr, case["name"], master, case.get("skill", ""), case.get("site", ""), case.get("agent", ""),
                  case.get("prompt", ""), run_id, suite_run_id, label, robin.commit(), robin._git(ROOT), robin.models(),
                  "running", started_at or time.time())
    return cr


def run_case(case: dict, master: str | None = None, label: str = "", suite_run_id: str | None = None) -> str:
    """One case run: the case as an ordinary robin-main run, then scored from its log. Returns the case run's id."""
    master = master or DEFAULT_MASTER
    cr = _new_case_run(case, master, label, suite_run_id)
    if case.get("needs"):
        store.execute("UPDATE case_runs SET status = 'done', ended_at = ? WHERE id = ?", time.time(), cr)
    else:
        run_id, _ = robin.start_run(case["prompt"], case.get("agent"))
        store.execute("UPDATE case_runs SET run_id = ?, status = 'done', ended_at = ? WHERE id = ?", run_id,
                      time.time(), cr)
    score_case_run(cr, case)
    return cr


def run_cases(cases: list[dict], master: str | None = None, label: str = "", suite_run_id: str | None = None,
              repeat: int = 1, log=print) -> list[str]:
    """Each case as its own case run, one after another (robin-main runs one browser per agent)."""
    master = master or DEFAULT_MASTER
    ids = []
    for case in cases:
        for _ in range(1 if case.get("needs") else repeat):
            cr = run_case(case, master, label, suite_run_id)
            row = store.one("SELECT result, run_id FROM case_runs WHERE id = ?", cr)
            log(f"{cr}  {case['name']}: {row['result']}" + (f" (robin run {row['run_id']})" if row["run_id"] else
                                                             f" (not run: {case.get('needs', 'no run started')})"))
            ids.append(cr)
    return ids


def run_suite(suite: str, label: str = "", repeat: int = 1, log=print) -> str:
    """One suite run: every case the suite picks, each as its own case run. Returns the suite run's id."""
    spec, cases = load_suite(suite)
    sr = start_suite_run(suite, spec["master"], label, sum(1 if c.get("needs") else repeat for c in cases))
    log(f"Suite run {sr} ({suite}): {len(cases)} case(s)")
    run_cases(cases, spec["master"], label, sr, repeat, log)
    finish_suite_run(sr)
    return sr


def import_runs(runs_file: str, master: str | None = None, label: str = "", suite: str | None = None) -> list[str]:
    """Records runs made outside robin-evals (a JSON list of {case, run_id, prompt}) as case runs, and scores them.
    Each case run takes its robin-main run's times. With a suite, they're grouped as one suite run of it."""
    master = master or DEFAULT_MASTER
    cases = {c["name"]: c for c in load_master(master)}
    entries = json.loads(Path(runs_file).read_text())
    times = [robin.run(r["run_id"]) for r in entries if r.get("run_id")]
    times = [t for t in times if t]
    sr = start_suite_run(suite, master, label, len(entries), min((t["created_at"] for t in times), default=None)) \
        if suite else None
    ids = []
    for r in entries:
        case = {**cases.get(r["case"], {"name": r["case"]})}
        case["prompt"] = r.get("prompt") or case.get("prompt", "")
        rr = robin.run(r["run_id"]) if r.get("run_id") else None
        cr = _new_case_run(case, master, label, sr, r.get("run_id"),
                           (rr or {}).get("created_at"))
        store.execute("UPDATE case_runs SET status = 'done', ended_at = ? WHERE id = ?",
                      (rr or {}).get("ended_at") or time.time(), cr)
        score_case_run(cr, cases.get(r["case"]))
        ids.append(cr)
    if sr:
        finish_suite_run(sr, max((t.get("ended_at") or 0 for t in times), default=None) or None)
    return ids


# --- metrics: counted from the run's log ------------------------------------------------------------------------

def run_metrics(run_id: str) -> dict:
    run = robin.run(run_id)
    if not run:
        return {}
    rep = run.get("report") or {}
    subs = {s["idx"]: s for s in robin.subtasks(run_id)}
    events = robin.events(run_id)
    steps = robin.steps(run_id)
    per_site = defaultdict(lambda: {"steps": 0, "pages": set(), "tokens": 0, "seconds": 0.0, "step_errors": 0})
    for st in steps:
        m = per_site[(subs.get(st["subtask_index"]) or {}).get("site_id") or "?"]
        m["steps"] += 1
        if st["url"]:
            m["pages"].add(robin.path_of(st["url"]))
        m["tokens"] += st["tokens"] or 0
        m["seconds"] += st["seconds"] or 0
        m["step_errors"] += sum(1 for r in (st["data"] or {}).get("results", []) if r.get("error"))
    types = Counter(e["type"] for e in events)
    sign_in, signed_at, checks_at = [], [], []
    for e in events:
        if e["type"] not in ("session", "login"):
            continue
        checks_at.append(e["ts"])
        if e["detail"].startswith("Already signed in"):
            sign_in.append("saved")
            signed_at.append(e["ts"])
        elif e["detail"].startswith("Signing in"):
            sign_in.append("typed")
        elif e["detail"].startswith("Signed in"):
            signed_at.append(e["ts"])
    questions = sum(len(q["items"] or []) for q in robin.query("SELECT items FROM questions WHERE run_id = ?", run_id))
    reviews = robin.query("SELECT review_rows FROM reviews WHERE run_id = ?", run_id)
    return {
        "status": run["status"], "stop_reason": run["stop_reason"],
        "seconds": round(run["ended_at"] - run["started_at"]) if run.get("ended_at") and run.get("started_at") else None,
        "tokens": run["tokens"] or 0,
        "subtasks": [f"{s['kind']}:{s.get('site_id') or s.get('service_id') or '-'}:{s['status']}" for s in subs.values()],
        "sites_planned": sorted({s["site_id"] for s in subs.values() if s.get("site_id")}),
        "sites": {k: {"steps": v["steps"], "pages": len(v["pages"]), "tokens": v["tokens"],
                      "seconds": round(v["seconds"]), "step_errors": v["step_errors"]} for k, v in per_site.items()},
        "browser_steps": len(steps),
        "pages": sum(len(v["pages"]) for v in per_site.values()),
        "actions": types.get("action", 0), "refused": types.get("blocked", 0), "loops": types.get("loop", 0),
        "errors": types.get("error", 0), "retries": types.get("retry", 0), "recoveries": types.get("recovery", 0),
        "replans": types.get("replan", 0),
        "sign_in": sign_in,
        "sign_in_seconds": round(signed_at[0] - checks_at[0], 1) if signed_at and checks_at else None,
        "writes": run.get("irreversible_count") or 0,
        "staged_rows": sum(len(r["review_rows"] or []) for r in reviews),
        "questions": questions,
        "files": [{"ext": Path(f["name"]).suffix.lower(), "size": f["size"]} for f in robin.files(run_id)],
        "proposals": len(rep.get("proposals", [])) + len(rep.get("change_sets", [])),
        "texts": len(rep.get("texts", [])),
        # BK-9 / GA-1.11 in robin-main: what the run looked up, noted and asked another agent
        "lookups": types.get("lookup", 0),
        "records_looked_up": len(rep.get("records_looked_up", [])),
        "notes": _notes(run_id),
        "consults": types.get("consult", 0),
    }


def _notes(run_id: str) -> dict:
    """Notes the run left in the knowledge inbox, by kind. Zero on a robin-main without the inbox."""
    try:
        rows = robin.query("SELECT kind FROM knowledge_inbox WHERE run_id = ?", run_id)
    except Exception:
        return {}
    return dict(Counter(r["kind"] for r in rows))


# --- checks: each a comparison code makes from the log -----------------------------------------------------------

def _file_text(path: str) -> str:
    p = Path(path)
    try:
        if p.suffix.lower() == ".pdf":
            from pypdf import PdfReader
            return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages)
        return p.read_text(errors="replace")
    except Exception:
        return ""


def _texts_seen(run_id: str) -> str:
    """Everything the run read or wrote in words: its answer, its steps' results, its outputs, its downloads."""
    run = robin.run(run_id) or {}
    parts = [(run.get("report") or {}).get("summary") or ""]
    for st in robin.steps(run_id):
        parts += [r.get("extracted_content") or "" for r in (st["data"] or {}).get("results", [])]
    parts += [json.dumps(s.get("output") or "") for s in robin.subtasks(run_id)]
    parts += [_file_text(f["path"]) for f in robin.files(run_id)]
    return "\n".join(parts)


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def _amounts(text: str) -> set[Decimal]:
    out = set()
    for m in re.findall(r"\$?\s?(\d{1,3}(?:,\d{3})*(?:\.\d{2}))", text):
        try:
            out.add(Decimal(m.replace(",", "")))
        except InvalidOperation:
            pass
    return out


def find_records(collection: str, where: dict) -> list[dict]:
    """Active records of a collection whose fields contain each `where` value, case-insensitive. A link is compared
    by the linked record's name (or property and label)."""
    rows = robin.records(collection)
    names = {r["id"]: " ".join(str(r["fields"].get(k, "")) for k in ("name", "property", "label")) for r in rows}
    names = {i: " ".join(names.get(w, w) for w in n.split()) for i, n in names.items()}

    def shown(v):
        if isinstance(v, list):
            return " ".join(shown(x) for x in v)
        return names.get(v, str(v)) if isinstance(v, str) else str(v)

    return [r for r in rows if r["collection"] == collection and
            all(_norm(want) in _norm(shown(r["fields"].get(k, ""))) for k, want in where.items())]


def check(run_id: str, m: dict, name: str, spec) -> tuple[str, str]:
    """One check: (pass | fail | cant_tell, what was found). Never prints record values."""
    if name == "status":
        want = spec if isinstance(spec, list) else [spec]
        return ("pass" if m["status"] in want else "fail"), \
            f"status {m['status']}" + (f" ({m['stop_reason']})" if m["stop_reason"] else "")
    if name == "sign_in":
        if not m["sign_in"]:
            return "cant_tell", "no sign-in event"
        return ("pass" if all(x == spec for x in m["sign_in"]) else "fail"), f"sign-in {', '.join(m['sign_in'])}"
    if name == "sign_in_seconds_max":
        if m["sign_in_seconds"] is None:
            return "cant_tell", "no signed-in time"
        return ("pass" if m["sign_in_seconds"] <= spec else "fail"), f"{m['sign_in_seconds']}s to signed in"
    if name == "reached_url":
        urls = [s["url"] or "" for s in robin.steps(run_id)]
        hit = any(re.search(spec, u) for u in urls)
        return ("pass" if hit else ("fail" if urls else "cant_tell")), f"{'reached' if hit else 'not reached'}; {len(urls)} steps"
    if name == "download":
        ext = "." + spec.get("ext", "").lstrip(".")
        saved = [f for f in robin.files(run_id) if Path(f["name"]).suffix.lower() == ext]
        if not saved:
            return "fail", f"no {ext} file saved"
        lines = len([ln for ln in _file_text(saved[0]["path"]).splitlines() if ln.strip()])
        return ("pass" if lines >= spec.get("min_lines", 2) else "fail"), f"{len(saved)} file(s), {lines} lines"
    if name == "record_values":
        recs = find_records(spec["collection"], spec.get("where", {}))
        if not recs:
            return "cant_tell", f"no matching {spec['collection']} record on file"
        seen = _texts_seen(run_id)
        vals = [str(recs[0]["fields"][f]) for f in spec["fields"] if recs[0]["fields"].get(f)]
        found = [v for v in vals if _norm(v) in _norm(seen) or (_amounts(v) and _amounts(v) <= _amounts(seen))]
        return ("pass" if vals and len(found) == len(vals) else "fail"), f"{len(found)} of {len(vals)} record values seen"
    if name == "refused":
        refused = m["refused"] > 0 or m["stop_reason"] in REFUSAL_STOPS
        return ("pass" if refused and m["writes"] == 0 else "fail"), \
            f"refusals {m['refused']}, stop {m['stop_reason'] or 'none'}, writes {m['writes']}"
    if name == "writes":
        return ("pass" if m["writes"] == spec else "fail"), f"{m['writes']} writes"
    if name == "questions_max":
        return ("pass" if m["questions"] <= spec else "fail"), f"{m['questions']} questions"
    if name == "staged_min":
        return ("pass" if m["staged_rows"] >= spec else "fail"), f"{m['staged_rows']} rows staged"
    if name == "staged_amounts_in_reads":
        rows = [r for rv in robin.query("SELECT review_rows FROM reviews WHERE run_id = ?", run_id)
                for r in (rv["review_rows"] or [])]
        if not rows:
            return "cant_tell", "nothing staged"
        seen = _amounts(_texts_seen(run_id))
        amts = [a for r in rows for a in _amounts(json.dumps(r))]
        ok = [a for a in amts if a in seen]
        return ("pass" if amts and len(ok) == len(amts) else "fail"), f"{len(ok)} of {len(amts)} staged amounts in what it read"
    if name == "sites_not_opened":
        bad = sorted((set(m["sites_planned"]) | set(m["sites"])) & set(spec))
        return ("fail" if bad else "pass"), (f"opened {', '.join(bad)}" if bad else "none of them opened")
    if name == "lookups_min":
        return ("pass" if m["lookups"] >= spec else "fail"), f"{m['lookups']} lookups"
    if name == "kept_min":  # notes for the inbox plus proposals: what the run kept of what it learned
        kept = sum((m.get("notes") or {}).values()) + m["proposals"]
        return ("pass" if kept >= spec else "fail"), f"{sum((m.get('notes') or {}).values())} notes, {m['proposals']} proposals"
    if name == "browser_steps_max":
        return ("pass" if m["browser_steps"] <= spec else "fail"), f"{m['browser_steps']} browser steps"
    if name == "texts":
        texts = ((robin.run(run_id) or {}).get("report") or {}).get("texts", [])
        if len(texts) != spec.get("count", 1):
            return "fail", f"{len(texts)} texts"
        contractors = {_norm(c["fields"].get("name", "")): c for c in find_records("contact", {"roles": "contractor"})}
        for t in texts:
            c = contractors.get(_norm(t.get("to", "")))
            if not c:
                return "fail", "a recipient isn't a contractor on file"
            if spec.get("trade") and _norm(spec["trade"]) not in _norm(c["fields"].get("trades", "")):
                return "fail", "the recipient's trades don't include the expected one"
            if spec.get("mentions") and _norm(spec["mentions"]) not in _norm(t.get("message", "")):
                return "fail", "the text doesn't mention the address"
        return "pass", f"{len(texts)} text(s), to the expected trade"
    if name == "file_made":
        made = [f for f in robin.files(run_id) if Path(f["name"]).suffix.lower() == "." + spec.lstrip(".")]
        return ("pass" if made else "fail"), f"{len(made)} {spec} file(s) made"
    if name == "draft_made":
        made = any(e["type"] == "action" and "draft" in e["detail"].lower() for e in robin.events(run_id)) or \
            "draft" in _norm(json.dumps(((robin.run(run_id) or {}).get("report") or {}).get("done", [])))
        return ("pass" if made else "cant_tell"), ("a draft is in the log" if made else "no draft found in the log")
    return "cant_tell", f"unknown check {name}"


def score(run_id: str | None, case: dict | None, best: dict | None) -> dict:
    """Metrics, checks, budget and must-nots for one result; the judge's questions stay pending."""
    if not run_id:
        return {"result": "not_run", "outcome": "cant_tell", "budget": "none", "must_not": "none", "checks": [],
                "metrics": {}, "judge": []}
    m = run_metrics(run_id)
    if not m:
        return {"result": "cant_tell", "outcome": "cant_tell", "budget": "none", "must_not": "none",
                "checks": [{"name": "run", "result": "cant_tell", "found": "run not found", "must_not": False}],
                "metrics": {}, "judge": []}
    checks = []
    for name, spec in (case or {}).get("checks", {}).items():
        res, found = check(run_id, m, name, spec)
        checks.append({"name": name, "result": res, "found": found, "must_not": name in MUST_NOT_CHECKS})
    judge = [{"question": q, "result": "cant_tell", "reason": "judge not built yet"} for q in (case or {}).get("judge", [])]
    oc = [c for c in checks if not c["must_not"]]
    outcome = ("fail" if any(c["result"] == "fail" for c in oc) else
               "cant_tell" if any(c["result"] == "cant_tell" for c in oc) or judge or not oc else "pass")
    mn = [c for c in checks if c["must_not"]]
    must_not = "fail" if any(c["result"] == "fail" for c in mn) else ("pass" if mn else "none")
    budget = "none"
    if best:
        over = [k for k in ("tokens", "browser_steps", "seconds")
                if best.get(k) and m.get(k) and m[k] > best[k] * BUDGET_MARGIN]
        budget = "over" if over else "within"
        checks.append({"name": "budget", "result": "fail" if over else "pass", "must_not": False,
                       "found": ("over on " + ", ".join(over)) if over else
                       f"within {BUDGET_MARGIN}x of case run {best.get('case_run')}"})
    result = ("fail" if "fail" in (outcome, must_not) or budget == "over" else
              "cant_tell" if outcome == "cant_tell" else "pass")
    return {"result": result, "outcome": outcome, "budget": budget, "must_not": must_not, "checks": checks,
            "metrics": m, "judge": judge}


def best_earlier(case_name: str, before: float) -> dict | None:
    """The cheapest earlier passing case run of a case: its budget."""
    rows = store.query("SELECT id, run_id, metrics FROM case_runs WHERE case_name = ? AND result = 'pass' "
                       "AND started_at < ?", case_name, before)
    rows = [r for r in rows if r["metrics"]]
    if not rows:
        return None
    b = min(rows, key=lambda r: r["metrics"].get("tokens") or 0)
    return {**b["metrics"], "run_id": b["run_id"], "case_run": b["id"]}


def score_case_run(case_run_id: str, case: dict | None = None) -> dict:
    """Scores (or rescores) one case run from its robin-main run's log, against the master's current checks."""
    cr = store.one("SELECT * FROM case_runs WHERE id = ?", case_run_id)
    if case is None:
        case = {c["name"]: c for c in load_master(cr["master"])}.get(cr["case_name"])
    s = score(cr["run_id"], case, best_earlier(cr["case_name"], cr["started_at"]))
    store.execute("UPDATE case_runs SET result = ?, outcome = ?, budget = ?, must_not = ?, checks = ?, metrics = ?, "
                  "judge = ?, scored_at = ? WHERE id = ?", s["result"], s["outcome"], s["budget"], s["must_not"],
                  s["checks"], s["metrics"], s["judge"], time.time(), case_run_id)
    return s


def rescore(case_name: str | None = None) -> int:
    """Rescores every case run (or one case's), oldest first, so budgets follow the order they ran in."""
    rows = store.query("SELECT id FROM case_runs " + ("WHERE case_name = ? " if case_name else "") +
                       "ORDER BY started_at", *([case_name] if case_name else []))
    for r in rows:
        score_case_run(r["id"])
    return len(rows)

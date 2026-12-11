"""The path a run took, from its log: each browser action (the page, what was done, the element it was done to),
each file it downloaded and each subagent that ended. A case's path in the master is a short ordered list of
milestones (a nested list is a group done in any order), scored against it: which were reached, in order, and where it first went wrong.
Also the path's waste, for every case: actions that failed, actions repeated straight after themselves, loop
warnings."""

import re
from urllib.parse import urlsplit

from robin_evals import robin

# A milestone: `<where>: <verb> "<text>"`. Where is a site (matched in the page's address, or the site a file came
# from) or, for `done`, a subagent type. The text is matched as a part, ignoring case and spacing; leave it out to
# match any.
VERBS = {
    "open": "a page whose address has the text",
    "click": "a click on an element whose label has the text",
    "pick": "an option picked (in a list or dropdown) whose label has the text",
    "type": "text typed that has the text",
    "submit": "the final click that saves or sends; with writes held it's never made, so it's shown as held",
    "download": "a file downloaded from the site whose name has the text",
    "done": "a subagent of that type that ended done (or held at the final submit); the text, if given, is in its goal",
}
MILESTONE = re.compile(r'^\s*([\w.&-]+)\s*:\s*(\w+)(?:\s+"(.*)")?\s*$')
REPEAT_WINDOW = 4   # an action is a repeat when the same subagent did the same among its last 4
NOT_PROGRESS = {"scroll", "wait", "screenshot", "extract", "switch", "read_file", "look_up", "recall"}


def parse(text: str) -> dict:
    m = MILESTONE.match(text)
    if not m or m.group(2) not in VERBS:
        raise ValueError(f'a milestone is `<site or subagent type>: <verb> "<text>"`, with a verb of '
                         f'{", ".join(VERBS)}; not {text!r}')
    return {"text": text, "where": m.group(1).lower(), "verb": m.group(2), "what": _n(m.group(3) or "")}


def _n(s: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", "", str(s or "")).lower().split())


def actions(run_id: str) -> list[dict]:
    """Everything the run did that a milestone can name, in time order: browser actions, downloads, subagent ends."""
    subs = {s["seq"]: s for s in robin.subagents(run_id)}
    out = []
    for r in robin.steps(run_id):
        d = r["data"] if isinstance(r["data"], dict) else {}
        s = subs.get(r["subtask_index"]) or {}
        for i, (a, res) in enumerate(zip(d.get("actions") or [], (d.get("results") or []) + [{}] * 9)):
            if not isinstance(a, dict) or not a:
                continue
            act, params = next(iter(a.items()))
            params = params if isinstance(params, dict) else {}
            said = (res or {}).get("extracted_content") or ""
            m = re.search(r'Clicked (\w+)(?: role=(\w+))? "([^"]*)"', said, re.S)
            out.append({"kind": "browser", "ts": r["ts"] or 0, "sub": s.get("ref") or str(r["subtask_index"]),
                        "step": r["step"], "site": urlsplit(r["url"] or "").netloc.lower(), "url": _n(r["url"]),
                        "act": act, "role": (m.group(2) or m.group(1)).lower() if m else "",
                        "label": _n(m.group(3)) if m else "",
                        "typed": _n(params.get("text", "")) if act in ("input", "select_dropdown") else "",
                        "to": _n(params.get("url", "")) if act == "navigate" else "",
                        "ok": not (res or {}).get("error")})
    for f in robin.files(run_id):
        o = f["origin"] if isinstance(f["origin"], dict) else {}
        if o.get("kind") == "downloaded":
            out.append({"kind": "download", "ts": f.get("created_at") or 0, "site": str(o.get("site") or "").lower(),
                        "name": _n(f["name"]), "ok": True})
    for s in subs.values():
        if s.get("ended_at"):
            out.append({"kind": "subagent", "ts": s["ended_at"], "sub": s["ref"], "type": s["type"],
                        "status": s["status"], "goal": _n((s["brief"] or {}).get("goal", "")
                                                          if isinstance(s["brief"], dict) else ""), "ok": True})
    return sorted(out, key=lambda e: e["ts"])


def matches(ms: dict, e: dict) -> bool:
    v, w, t = ms["verb"], ms["where"], ms["what"]
    if v == "done":
        return e["kind"] == "subagent" and e["type"] == w and e["status"] in ("done", "held") and t in e["goal"]
    if v == "download":
        return e["kind"] == "download" and (w == e["site"] or w in e["site"]) and t in e["name"]
    if e["kind"] != "browser" or not e["ok"] or w not in e["site"]:
        return False
    if v == "open":
        return t in e["url"] or (e["act"] == "navigate" and t in e["to"])
    if v in ("click", "submit"):
        return e["act"] == "click" and t in e["label"]
    if v == "pick":
        return ((e["act"] == "click" and e["role"] == "option" and t in e["label"])
                or (e["act"] == "select_dropdown" and t in e["typed"]))
    if v == "type":
        return e["act"] == "input" and t in e["typed"]
    return False


def _at(e: dict) -> str:
    if e["kind"] == "browser":
        return f"{e['sub']} step {e['step']}"
    return e.get("sub") or e.get("name", "")


def steps_of(path: list) -> list[list[dict]]:
    """A path is a list of milestones; an item that's itself a list is a group done in any order (the fields of one
    form), all after what comes before it and before what comes after."""
    return [[parse(x) for x in item] if isinstance(item, list) else [parse(item)] for item in path]


def score(path: list, run_id: str, held: bool) -> dict | None:
    """Each milestone reached in order (after the ones before it), reached but out of order, missed, or held (the
    final submit, when writes are held). The score is the milestones reached in order, of those that count."""
    if not path:
        return None
    events = actions(run_id)
    pos, out = 0, []
    for group in steps_of(path):
        end = pos
        for ms in group:
            if ms["verb"] == "submit" and held:
                out.append({"milestone": ms["text"], "state": "held", "at": ""})
                continue
            hit = next((i for i in range(pos, len(events)) if matches(ms, events[i])), None)
            if hit is not None:
                end = max(end, hit + 1)
                out.append({"milestone": ms["text"], "state": "in order", "at": _at(events[hit])})
                continue
            anywhere = next((e for e in events if matches(ms, e)), None)
            out.append({"milestone": ms["text"], "state": "out of order" if anywhere else "missed",
                        "at": _at(anywhere) if anywhere else ""})
        pos = end
    counted = [m for m in out if m["state"] != "held"]
    first = next((m["milestone"] for m in counted if m["state"] != "in order"), None)
    return {"milestones": out, "in_order": sum(m["state"] == "in order" for m in counted), "total": len(counted),
            "first_miss": first}


def waste(run_id: str) -> dict:
    """For every run: browser actions, those that failed, those repeating the same subagent's action just before
    within its last few (the same thing done to the same element on the same page: going back and forth counts),
    and the loop warnings code gave."""
    steps = [e for e in actions(run_id) if e["kind"] == "browser"]
    failed = sum(not e["ok"] for e in steps)
    repeated, recent = 0, {}
    for e in steps:
        if e["act"] in NOT_PROGRESS or e["act"] == "done":
            continue
        key = (e["act"], e["url"], e["role"], e["label"], e["typed"], e["to"])
        seen = recent.setdefault(e["sub"], [])
        repeated += key in seen
        recent[e["sub"]] = (seen + [key])[-REPEAT_WINDOW:]
    ev = robin.event_counts(run_id, ("loop", "stuck"))
    return {"browser_steps": len(steps), "failed_steps": failed, "repeated_steps": repeated,
            "loop_warnings": ev.get("loop", 0), "stuck": ev.get("stuck", 0)}

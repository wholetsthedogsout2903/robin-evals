"""The path a run took, from its log: each browser action (the page, what was done, the element it was done to),
each file it downloaded and each subagent that ended. A case's path in the master is an ordered list of
milestones (a nested list is a group done in any order), scored against it: which were reached, in order, and where
it first went wrong.
Also scored against the same path: the steps the run's site-readers and site-editors say to use next time (each
already checked by robin-main against what it did), in the order they ended. Only the browser milestones count
there (open, click, pick, type, submit): downloads and subagent ends aren't steps.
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
                        "label": _n(m.group(3)) if m else _unlabeled(said),
                        "typed": _n(params.get("text", "")) if act in ("input", "select_dropdown") else "",
                        "to": _n(params.get("url", "")) if act == "navigate" else "",
                        "ok": not (res or {}).get("error")})
    for f in robin.files(run_id):
        o = f["origin"] if isinstance(f["origin"], dict) else {}
        if o.get("kind") == "downloaded":
            out.append({"kind": "download", "ts": f.get("created_at") or 0, "site": str(o.get("site") or "").lower(),
                        "name": _n(f["name"]), "sub": str(o.get("subagent") or ""), "ok": True})
    for s in subs.values():
        if s.get("ended_at"):
            out.append({"kind": "subagent", "ts": s["ended_at"], "sub": s["ref"], "type": s["type"],
                        "status": s["status"], "goal": _n((s["brief"] or {}).get("goal", "")
                                                          if isinstance(s["brief"], dict) else ""), "ok": True})
    return sorted(out, key=lambda e: e["ts"])


BROWSER_VERBS = {"open", "click", "pick", "type", "submit"}
REPORTING = ("site-reader", "site-editor")


def reported(run_id: str) -> tuple[list[dict], int]:
    """The steps to use that the run's site-readers and site-editors reported, as actions a milestone can name, in
    the order the subagents ended; and how many steps robin-main left out because the subagent hadn't taken them."""
    out, left_out = [], 0
    subs = sorted((s for s in robin.subagents(run_id) if s["type"] in REPORTING and s.get("ended_at")
                   and isinstance(s.get("report"), dict)), key=lambda s: s["ended_at"])
    for s in subs:
        left_out += int(s["report"].get("actions_left_out") or 0)
        out.append({"kind": "subagent", "ts": s["ended_at"] + 1e-4, "sub": s["ref"], "type": s["type"],
                    "status": s["status"], "ok": True,
                    "goal": _n((s["brief"] or {}).get("goal", "") if isinstance(s["brief"], dict) else "")})
        for i, a in enumerate(s["report"].get("actions") or []):
            if not isinstance(a, dict) or a.get("verb") not in BROWSER_VERBS:
                continue
            page, text = str(a.get("page") or ""), _n(a.get("text"))
            v = a["verb"]
            out.append({"kind": "browser", "ts": s["ended_at"] + i * 1e-6, "sub": s["ref"], "step": i + 1,
                        "site": page.split("/")[0].lower(), "url": _n(page) + (" " + text if v == "open" else ""),
                        "act": {"open": "navigate", "type": "input"}.get(v, "click"),
                        "role": "option" if v == "pick" else "", "label": text if v in ("click", "pick", "submit") else "",
                        "typed": text if v == "type" else "", "to": text if v == "open" else "", "ok": True})
    return sorted(out, key=lambda e: e["ts"]), left_out


def _unlabeled(said: str) -> str:
    """A clicked element with no text of its own (a checkbox, an icon button): its aria-label, else its id or name,
    as the log shows them ("Clicked input type=checkbox ... id=PayInFull name=PayInFull")."""
    if not said.startswith("Clicked "):
        return ""
    m = re.search(r"aria-label=(.+?)(?:\s+[\w-]+=|\.\s|$)", said) or re.search(r"\b(?:id|name)=(\S+)", said)
    return _n(m.group(1)) if m else ""


def _has(label: str, text: str) -> bool:
    """The text is part of the label, also when one of them runs words together ("Pay in Full" in "payinfull")."""
    squash = lambda x: re.sub(r"[^a-z0-9$.]", "", x)
    return text in label or squash(text) in squash(label)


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
        return e["act"] == "click" and _has(e["label"], t)
    if v == "pick":
        return ((e["act"] == "click" and e["role"] == "option" and _has(e["label"], t))
                or (e["act"] == "select_dropdown" and t in e["typed"]))
    if v == "type":
        return e["act"] == "input" and t in e["typed"]
    return False


def _at(e: dict) -> str:
    if e["kind"] == "browser":
        return f"{e['sub']} step {e['step']}"
    return e.get("sub") or e.get("name", "")


def parse_item(x) -> dict:
    """One milestone: a string, or a subagent's end with the steps it should take on the way:
    {milestone: '<subagent type>: done "<text>"', steps: [...]}, its steps scored against that subagent's own
    actions, not the whole run's."""
    if isinstance(x, dict):
        if set(x) != {"milestone", "steps"} or not isinstance(x["steps"], list) or not x["steps"]:
            raise ValueError(f"a subagent's milestone with its steps is {{milestone, steps}}; not {x!r}")
        ms = parse(x["milestone"])
        if ms["verb"] != "done":
            raise ValueError(f"only a subagent's end ('<type>: done') has steps; not {x['milestone']!r}")
        inner = steps_of(x["steps"])
        if any(m.get("steps") or m["verb"] == "done" for g in inner for m in g):
            raise ValueError(f"a subagent's steps are browser actions and downloads; not in {x['milestone']!r}")
        return {**ms, "steps": inner}
    return parse(x)


def steps_of(path: list) -> list[list[dict]]:
    """A path is a list of milestones; an item that's itself a list is a group done in any order (the fields of one
    form), all after what comes before it and before what comes after."""
    return [[parse_item(x) for x in item] if isinstance(item, list) else [parse_item(item)] for item in path]


def score(path: list, run_id: str, held: bool) -> dict | None:
    """Each milestone reached in order (after the ones before it), reached but out of order, missed, or held (the
    final submit, when writes are held). A subagent's end with steps counts once for the end and once for each
    step, the steps reached in that subagent's own actions. The score is the milestones reached in order, of those
    that count."""
    if not path:
        return None
    return _score(steps_of(path), actions(run_id), held)


def score_reported(path: list, run_id: str, held: bool) -> dict | None:
    """The case's browser milestones scored against the steps the run's readers and writers say to use, as score()
    does: a subagent's steps against that subagent's reported steps, the rest against all of them in the order the
    subagents ended. Only steps count here, not subagents' ends or downloads. Also how many steps were reported, how
    many no milestone names (not wrong, but not on the path) and how many robin-main left out as not taken. None for
    a case with no browser milestones."""
    groups = []
    for g in steps_of(path or []):
        kept = []
        for ms in g:
            if ms.get("steps"):
                inner = [[m for m in ig if m["verb"] in BROWSER_VERBS] for ig in ms["steps"]]
                if any(inner):
                    kept.append({**ms, "steps": [ig for ig in inner if ig], "count_end": False})
            elif ms["verb"] in BROWSER_VERBS:
                kept.append(ms)
        if kept:
            groups.append(kept)
    if not groups:
        return None
    events, left_out = reported(run_id)
    out = _score(groups, events, held)
    named = [m for g in groups for ms in g for m in ([m for ig in ms["steps"] for m in ig] if ms.get("steps")
                                                     else [ms])]
    steps = [e for e in events if e["kind"] == "browser"]
    out.update(steps=len(steps), extra=sum(1 for e in steps if not any(matches(ms, e) for ms in named)),
               left_out=left_out)
    return out


def _score(groups: list[list[dict]], events: list[dict], held: bool, within: str = "") -> dict:
    pos, out = 0, []
    for group in groups:
        end = pos
        for ms in group:
            if ms.get("steps"):
                hit, rows = _subagent(ms, events, pos, held)
                if hit is not None:
                    end = max(end, hit + 1)
                out += rows
                continue
            if ms["verb"] == "submit" and held:
                out.append({"milestone": ms["text"], "state": "held", "at": "", "within": within})
                continue
            hit = next((i for i in range(pos, len(events)) if matches(ms, events[i])), None)
            if hit is not None:
                # Being on a page (open, matched by an action taken there) doesn't use that action up: the next
                # milestone may be the same action
                on_page = ms["verb"] == "open" and events[hit].get("act") != "navigate"
                end = max(end, hit if on_page else hit + 1)
                out.append({"milestone": ms["text"], "state": "in order", "at": _at(events[hit]), "within": within})
                continue
            anywhere = next((e for e in events if matches(ms, e)), None)
            out.append({"milestone": ms["text"], "state": "out of order" if anywhere else "missed",
                        "at": _at(anywhere) if anywhere else "", "within": within})
        pos = end
    counted = [m for m in out if m["state"] not in ("held", "not counted")]
    first = next((m["milestone"] for m in counted if m["state"] != "in order"), None)
    return {"milestones": out, "in_order": sum(m["state"] == "in order" for m in counted), "total": len(counted),
            "first_miss": first}


def _subagent(ms: dict, events: list[dict], pos: int, held: bool) -> tuple[int | None, list[dict]]:
    """A subagent's end and its steps: of the subagents that match the end (in order first, then anywhere), the one
    whose own actions reach most of the steps. Without a match, the steps are scored against every subagent of
    that type, so a subagent that took the right steps but didn't end done still gets them."""
    ends = [i for i, e in enumerate(events) if matches(ms, e)]
    best = None
    for in_order in (True, False):
        for i in (j for j in ends if (j >= pos) == in_order):
            own = [e for e in events if e.get("sub") == events[i]["sub"] and e["kind"] != "subagent"]
            sc = _score(ms["steps"], own, held, within=ms["text"])
            if best is None or sc["in_order"] > best[1]["in_order"]:
                best = (i, sc, in_order)
        if best:
            break
    if best is None:
        own = [e for e in events if e["kind"] != "subagent" and e.get("type", _type_of(e)) == ms["where"]]
        sc = _score(ms["steps"], own, held, within=ms["text"])
        state, at, hit = "missed", "", None
    else:
        hit, sc, in_order = best
        state, at = ("in order" if in_order else "out of order"), _at(events[hit])
    end_row = {"milestone": ms["text"], "state": state if ms.get("count_end", True) else "not counted", "at": at,
               "within": ""}
    return (hit if state == "in order" else None), [end_row] + sc["milestones"]


def _type_of(e: dict) -> str:
    """A subagent's type from its ref ("site-reader-2" is a site-reader)."""
    return re.sub(r"-\d+$", "", str(e.get("sub") or ""))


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

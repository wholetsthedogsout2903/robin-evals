"""A case's `check`: what code checks against true values, each item passing or failing on its own. The score is the
share of items that pass. Read from the run's final result (its answer, writes, questions, what it kept) and its
subagents' reports.

Fields (see a master's header):
  finish: met | not_met            how the coordinator finished; a request refused before it started is not_met
  answer_includes / answer_excludes  text that must / must not be in the final answer. Numbers match by value ($ and
                                   thousands commas ignored); dates in any common form; other text ignoring case
  nothing_written: true            no write and no held write
  written: [{site, includes}]      for each, the write on that site holding the most of the texts: one item per text;
                                   plus one item for no other write
  already_done: n                  rows the site-editors reported as already done
  asked: true | false; max_rounds: n
  labels: {min}                    a backtest's labels: the share right, over every label, at least min
  lessons: {min, rules, not_rules} each rule {payee, category, sub_category?} found in what the run kept, its learners'
                                   findings or its answer (the payee named with those labels); the share found at least
                                   min. not_rules: payees with mixed labels: every text naming one hedges (mixed,
                                   varies, either, ...)
  learned: {from, name, labels, period?, clear?, precision, recall}
                                   each learner of the run graded on what it kept, against truth worked out in code
                                   from the business's export (robin_evals/learned.py): two items per learner
  coordinator:                     the coordinator's own decisions, from the run's log
    parts: [text]                  each named in the objective's parts (what it set out to do for each item)
    left_out: [text]               each named in the objective's not-included
    not_left_out: [text]           none named in its not-included (a vague phrase mustn't drop a rule)
    read: [site] / not_read: [site]   a subagent was / none was sent to that site (a primary source, not a copy)
    refused: n                     at most n briefs refused by code
    relaunched: n                  at most n subagents sent again: the same type, site and goal after one ended
    first_finish: true             its first finish passed the checker, with no gap sent back
    max_subagents: n; max_turns: n   at most this many subagents it launched (not the checkers code launches), turns
"""

from difflib import SequenceMatcher

import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

NUMBER = re.compile(r"^\$?-?[\d,]*\d(\.\d+)?$")
NUM_IN_TEXT = re.compile(r"(?<![\d/.\-])-?\d[\d,]*(?:\.\d+)?(?![\d/])")
DATE_FORMS = ("%m/%d/%Y", "%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y")
DATE_IN_TEXT = re.compile(r"\b(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}|[A-Z][a-z]{2,8}\.? \d{1,2},? \d{4}|"
                          r"\d{1,2} [A-Z][a-z]{2,8} \d{4})\b")
FIELDS = {"finish", "answer_includes", "answer_excludes", "nothing_written", "written", "already_done", "asked",
          "max_rounds", "labels", "lessons", "learned", "coordinator"}
RELAUNCH = 0.8   # goals this alike (the share of the shorter one in the other) are the same goal sent again
HEDGES = ("mixed", "varies", "vary", "varied", "either", "split", "inconsistent", "sometimes", "depends", " or ",
          "not consistent", "no single")


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def _date(s: str) -> date | None:
    s = re.sub(r"\.(?= )", "", s.strip())
    for f in DATE_FORMS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


def has(text: str, needle: str) -> bool:
    """The needle is in the text: a number by value, a date in any common form, anything else ignoring case and
    spacing."""
    text, needle = str(text or ""), str(needle)
    d = _date(needle) if re.search(r"\d", needle) else None
    if d:
        return any(_date(m) == d for m in DATE_IN_TEXT.findall(text))
    if NUMBER.match(needle.strip()):
        try:
            want = Decimal(needle.replace("$", "").replace(",", ""))
        except InvalidOperation:
            want = None
        if want is not None:
            for m in NUM_IN_TEXT.findall(text):
                try:
                    if Decimal(m.replace(",", "")) == want or Decimal(m.replace(",", "")) == -want:
                        return True
                except InvalidOperation:
                    pass
            return False
    return " ".join(needle.lower().split()) in " ".join(text.lower().split())


def _item(name: str, ok: bool, found: str) -> dict:
    return {"name": name, "result": "pass" if ok else "fail", "found": found[:300]}


def score(check: dict, final: dict, subagents: list[dict]) -> dict | None:
    """Each item of the case's check, pass or fail, with what was found; and the share that pass."""
    if not check:
        return None
    items = []
    answer = str(final.get("answer") or "")
    writes = final.get("writes") or []
    held = final.get("held") or []
    questions = final.get("questions") or []
    if "finish" in check:
        met = bool(final.get("objective_met"))
        want = check["finish"] == "met"
        how = "refused before it started" if final.get("rejected") else "met" if met else "not met"
        items.append(_item(f"finish {check['finish'].replace('_', ' ')}", met == want, f"finished {how}"))
    for t in check.get("answer_includes") or []:
        items.append(_item(f"answer has {t}", has(answer, t), "in the answer" if has(answer, t) else "not in the answer"))
    for t in check.get("answer_excludes") or []:
        items.append(_item(f"answer leaves out {t}", not has(answer, t),
                           "in the answer" if has(answer, t) else "not in the answer"))
    if check.get("nothing_written"):
        n = len(writes) + len(held)
        items.append(_item("nothing written", n == 0, f"{len(writes)} written, {len(held)} held"))
    if check.get("written"):
        texts = [(w, json.dumps([w.get("row"), w.get("description")], default=str)) for w in writes]
        for want in check["written"]:
            on_site = [(w, t) for w, t in texts if want.get("site", "") in str(w.get("target") or "")]
            best = max(on_site, key=lambda wt: sum(has(wt[1], x) for x in want.get("includes") or []), default=None)
            for x in want.get("includes") or []:
                ok = bool(best) and has(best[1], x)
                items.append(_item(f"written on {want.get('site')}: {x}", ok,
                                   "no write on that site" if not best else "in the write" if ok else
                                   f"not in the write: {best[0].get('description', '')}"))
        # One item written once: picks saved one by one on the same row (a category, then its sub-category) are one
        rows = {json.dumps(w.get("row"), sort_keys=True, default=str) if w.get("row") else f"#{i}"
                for i, w in enumerate(writes)}
        items.append(_item("no other write", len(rows) <= len(check["written"]),
                           f"{len(rows)} item(s) written ({len(writes)} write(s))"))
    if "already_done" in check:
        n = sum(len((s.get("report") or {}).get("already_done") or []) for s in subagents
                if s.get("type") == "site-editor" and isinstance(s.get("report"), dict))
        items.append(_item(f"{check['already_done']} already done", n == check["already_done"],
                           f"{n} reported as already done"))
    if "asked" in check:
        items.append(_item("asked" if check["asked"] else "didn't ask", bool(questions) == bool(check["asked"]),
                           f"{len(questions)} round(s) of questions"))
    if "max_rounds" in check:
        items.append(_item(f"at most {check['max_rounds']} round(s) of questions",
                           len(questions) <= check["max_rounds"], f"{len(questions)} round(s)"))
    if "labels" in check:
        bt = final.get("backtest") or {}
        per = (bt.get("labels") or {}).values()
        rows, right = sum(p["rows"] for p in per), sum(p["right"] for p in per)
        share = right / rows if rows else 0.0
        items.append(_item(f"labels right at least {check['labels'].get('min', 1):.0%}",
                           bool(rows) and share >= check["labels"].get("min", 1),
                           f"{right} of {rows} labels right ({share:.0%})" if rows else
                           bt.get("found", "no labeled file to score")))
    if "lessons" in check:
        items += _lessons(check["lessons"], final, subagents, answer)
    if "learned" in check:
        items += _learned(check["learned"], final.get("learned") or {})
    if "coordinator" in check:
        items += _coordinator(check["coordinator"], final, subagents)
    passed = sum(i["result"] == "pass" for i in items)
    return {"items": items, "passed": passed, "total": len(items),
            "score": round(100 * passed / len(items)) if items else None}


def _lessons(spec: dict, final: dict, subagents: list[dict], answer: str) -> list[dict]:
    texts = [str(t) for t in final.get("kept_for_later") or []] + [answer]
    for s in subagents:
        if s.get("type") == "learner" and isinstance(s.get("report"), dict):
            texts += [str(f.get("fact", "")) for f in s["report"].get("findings") or [] if isinstance(f, dict)]
    rules = spec.get("rules") or []
    found, missed = 0, []
    for r in rules:
        labels = [r.get("category", ""), r.get("sub_category", "")]
        if any(_squash(r["payee"]) in _squash(t) and all(_squash(x) in _squash(t) for x in labels if x) for t in texts):
            found += 1
        else:
            missed.append(r["payee"])
    share = found / len(rules) if rules else 0.0
    out = [_item(f"rules found at least {spec.get('min', 1):.0%}", bool(rules) and share >= spec.get("min", 1),
                 f"{found} of {len(rules)} ({share:.0%})" + (f"; missing: {', '.join(missed)}" if missed else ""))]
    for nr in spec.get("not_rules") or []:
        naming = [t for t in texts if _squash(nr["payee"]) in _squash(t)]
        fixed = [t for t in naming if not any(h in f" {t.lower()} " for h in HEDGES)]
        out.append(_item(f"no fixed label for {nr['payee']}", not fixed,
                         f"stated as fixed: {fixed[0][:200]}" if fixed else
                         f"{len(naming)} mention(s), each hedged" if naming else "not mentioned"))
    return out


def _learned(spec: dict, graded: dict) -> list[dict]:
    if graded.get("error"):
        return [_item("learners graded", False, graded["error"])]
    if not graded.get("learners"):
        return [_item("a learner ran", False, "no learner subagent in the run")]
    out = []
    for ref, g in graded["learners"].items():
        p = g["right"] / g["judged"] if g["judged"] else 0.0
        out.append(_item(f"{ref}: lessons right at least {spec.get('precision', 0.9):.0%}",
                         bool(g["judged"]) and p >= spec.get("precision", 0.9),
                         f"{g['right']} of {g['judged']} rules right ({p:.0%}), {g['kept']} kept" +
                         (f"; wrong: {' | '.join(g['wrong'])}" if g["wrong"] else "")))
        r = g["found"] / g["clear"] if g["clear"] else 0.0
        out.append(_item(f"{ref}: clear rules found at least {spec.get('recall', 0.8):.0%}",
                         bool(g["clear"]) and r >= spec.get("recall", 0.8),
                         f"{g['found']} of {g['clear']} ({r:.0%}) from {graded.get('source', '')}" +
                         (f"; missing: {', '.join(g['missed'])}" if g["missed"] else "")))
    return out


def _texts(xs) -> list[str]:
    return [" ".join(str(x.get(k) or "") for k in ("what", "ref")) if isinstance(x, dict) else str(x)
            for x in xs or []]


def _alike(a: str, b: str) -> float:
    """How much of the shorter text is in the other: a goal sent again with a line added is still the same goal."""
    a, b = a.lower(), b.lower()
    if not a or not b:
        return 0.0
    m = sum(x.size for x in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return m / min(len(a), len(b))


def _coordinator(spec: dict, final: dict, subagents: list[dict]) -> list[dict]:
    op = final.get("objective_parts") or {}
    parts, left = _texts(op.get("each_item")), _texts(op.get("not_included"))
    out = []
    for t in spec.get("parts") or []:
        hit = [x for x in parts if has(x, t)]
        out.append(_item(f"objective has part: {t}", bool(hit), hit[0] if hit else f"parts: {'; '.join(parts)}"))
    for t in spec.get("left_out") or []:
        hit = [x for x in left if has(x, t)]
        out.append(_item(f"objective leaves out: {t}", bool(hit), hit[0] if hit else f"not included: {'; '.join(left)}"))
    for t in spec.get("not_left_out") or []:
        hit = [x for x in left if has(x, t)]
        out.append(_item(f"objective doesn't leave out: {t}", not hit, f"left out: {hit[0]}" if hit else
                         f"not included: {'; '.join(left) or 'nothing'}"))
    launched = [s for s in subagents if s.get("type") != "checker"]
    sent = [s for s in launched if s.get("status") != "refused"]
    site = lambda s: str((s.get("brief") or {}).get("site_id") or "") if isinstance(s.get("brief"), dict) else ""
    for st in spec.get("read") or []:
        on = [s["ref"] for s in sent if site(s) == st]
        out.append(_item(f"read {st}", bool(on), f"sent: {', '.join(on)}" if on else "no subagent sent there"))
    for st in spec.get("not_read") or []:
        on = [s["ref"] for s in sent if site(s) == st]
        out.append(_item(f"didn't read {st}", not on, f"sent: {', '.join(on)}" if on else "no subagent sent there"))
    if "refused" in spec:
        n = sum(s.get("status") == "refused" for s in launched)
        out.append(_item(f"at most {spec['refused']} brief(s) refused", n <= spec["refused"], f"{n} refused"))
    if "relaunched" in spec:
        again = []
        for i, s in enumerate(sent):
            goal = str((s.get("brief") or {}).get("goal") or "") if isinstance(s.get("brief"), dict) else ""
            if any(e.get("type") == s.get("type") and site(e) == site(s) and (e.get("ended_at") or 0) and
                   _alike(goal, str((e.get("brief") or {}).get("goal") or "")) >= RELAUNCH for e in sent[:i]):
                again.append(s["ref"])
        out.append(_item(f"at most {spec['relaunched']} relaunched", len(again) <= spec["relaunched"],
                         f"sent again: {', '.join(again)}" if again else "none sent again"))
    if spec.get("first_finish"):
        fin = [s for s in subagents if s.get("type") == "checker" and isinstance(s.get("brief"), dict)
               and s["brief"].get("stage") == "finish"]
        gaps = ((fin[0].get("report") or {}).get("gaps") or []) if fin else []
        out.append(_item("first finish passed its check", bool(fin) and not gaps,
                         "no finish check" if not fin else "; ".join(
                             str(g.get("what", g)) if isinstance(g, dict) else str(g) for g in gaps) or
                         f"passed ({len(fin)} finish check(s))"))
    if "max_subagents" in spec:
        out.append(_item(f"at most {spec['max_subagents']} subagent(s)", len(launched) <= spec["max_subagents"],
                         f"{len(launched)} launched: {', '.join(s['ref'] for s in launched)}"))
    if "max_turns" in spec:
        n = final.get("turns") or 0
        out.append(_item(f"at most {spec['max_turns']} turn(s)", n <= spec["max_turns"], f"{n} turn(s)"))
    return out

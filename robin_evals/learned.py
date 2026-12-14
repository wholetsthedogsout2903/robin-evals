"""What each learner kept, graded against truth worked out in code from the business's own labeled history (its
newest export from a site), not written by hand. Per learner subagent of the run:
  precision  of the rules its kept lessons state (a payee with labels), the share that hold over the whole history:
             the payee's usual labels, and either `holds` or more of its rows have them or the lesson says it varies
             (mixed, usually, when, unless, ...). Payees with fewer than `clear.rows` rows aren't judged
  recall     of the payees with a clear rule in the period (`clear.rows` or more labeled rows, `clear.share` or more
             of them one label), the share it kept a lesson for with those labels

A case's `learned` (see check.py):
  from: {site, name_starts, ext}   the export: the newest file downloaded from that site matching these
  name: Name                       the column naming the payee
  labels: [Category, Sub-Category] the label columns, broadest first
  period: {date: Date, from: 11/01/2026, to: 11/30/2026}   the rows recall is worked out from (all when left out)
  clear: {rows: 2, share: 1.0}; holds: 0.8
  precision: 0.9, recall: 0.8      the shares each learner needs to pass
"""

import csv
import io
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from robin_evals import robin

HEDGES = ("mixed", "varies", "vary", "varied", "either", "split", "inconsistent", "sometimes", "depends", " or ",
          "not consistent", "no single", "usually", "mostly", "also ", " vs", "when ", " if ", "unless",
          "otherwise", "except", "depending", "typically", "most ", "both")
RATE = re.compile(r"\b\d+\s*/\s*\d+\b|\b\d+(?:\.\d+)?%")   # "98/165 rows", "95%": the lesson says how often
# Words dropped from a payee's name: joiners and a bank line's own words
JOINERS = {"the", "of", "to", "from", "and", "inc", "llc", "co", "corp", "payment", "payments", "des", "date", "id",
           "ppd", "web", "pos", "a", "in", "for", "at", "on", "by"}
# Words any bank line or lesson may use: a payee named only by these isn't told apart
GENERIC = {"debit", "credit", "card", "purchase", "interest", "deposit", "deposits", "income", "check", "checks",
           "tax", "taxes", "transfer", "transfers", "fee", "fees", "online", "mobile", "ach", "withdrawal", "refund",
           "service", "services", "charge", "bank", "rent", "rents", "utility", "utilities", "city", "monthly",
           "misc", "other", "atm", "wire", "loan", "insurance"}
# How the money moved, not who it went to: a lesson may leave these out ("James Apfel" for "Zelle payment to James
# Apfel")
CHANNELS = {"zelle", "venmo", "paypal", "cash", "app"}
SAMPLE = 5


def payee(name: str) -> str:
    """A payee as people name it: the bank's company name when the row has one, without ids, card numbers and
    dates ("ORIG CO NAME:Apartments.com ORIG ID:123 ..." is "apartments.com"; "THE HOME DEPOT 2745" is "the home
    depot")."""
    s = str(name or "")
    m = re.search(r"ORIG CO NAME:\s*(.+?)\s+ORIG ID", s, re.I)
    if m:
        s = m.group(1)
    s = re.sub(r"\*\S*\d\S*", " ", s).replace("*", " ")   # "AMAZON MKTPL*2B3C4" -> "AMAZON MKTPL"
    words = [w for w in re.split(r"\s+", s.strip()) if w and not re.search(r"\d", w) and w not in ("...", "#")]
    return " ".join(w.strip(".,;:").lower() for w in words if w.strip(".,;:"))


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:\.[a-z0-9]+)*", str(text).lower())


def _marks(p: str) -> set[str]:
    """The words of a payee's name, without joiners: none when they're all generic words."""
    marks = {w for w in _words(p) if w not in JOINERS and len(w) >= 2}
    return marks if marks - GENERIC - CHANNELS else set()


def _starts(word: str, mark: str) -> bool:
    """The word is the mark or starts with it; a short mark may be its abbreviation ("twp" for "township")."""
    if word.startswith(mark):
        return True
    if len(mark) <= 4 and word[:1] == mark[:1] and len(word) > len(mark):
        it = iter(word)
        return all(ch in it for ch in mark)
    return False


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def named_in(text: str, p: str) -> bool:
    """The payee is named in the text: the words of its name that aren't generic start words of the text close
    together, with a short one maybe abbreviated beside one spelled out ("Northville Twp" in "Northville Township");
    or the whole name is in it run together."""
    marks = _marks(p)
    if not marks:
        return False
    need = marks - CHANNELS
    words = _words(text)
    span = 2 * len(marks) + 2
    for i, w in enumerate(words):
        near = words[i:i + span]
        sure = {m for m in need if any(x.startswith(m) for x in near)}
        if any(w.startswith(m) for m in need - GENERIC) and sure - GENERIC and all(m in sure or any(_starts(x, m) for x in near) for m in need):
            return True
    return len(_squash(p)) >= 5 and _squash(p) in _squash(text)


def _date(s: str) -> datetime | None:
    for f in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return datetime.strptime(str(s).strip(), f)
        except ValueError:
            pass
    return None


def truth(rows: list[dict], spec: dict, period: dict | None = None) -> dict:
    """Each payee's labels over the rows in the period (all when none): its labeled rows, its usual labels and their
    share, each label column's values, and whether that's a clear rule; and every label value the history uses
    (to find labels named in a lesson)."""
    labels, period = spec.get("labels") or ["Category"], period or {}
    lo, hi = _date(period.get("from", "")), _date(period.get("to", ""))
    vocab = {lb: sorted({r.get(lb, "").strip() for r in rows if r.get(lb, "").strip()}, key=len, reverse=True)
             for lb in labels}
    by = defaultdict(list)
    for r in rows:
        if not r.get(labels[0], "").strip():
            continue                              # not labeled yet
        d = _date(r.get(period.get("date", ""), "")) if period else None
        if period and (not d or (lo and d < lo) or (hi and d > hi)):
            continue
        p = payee(r.get(spec.get("name", "Name"), ""))
        if _marks(p):
            by[p].append(tuple(r.get(lb, "").strip() for lb in labels))
    clear = spec.get("clear") or {}
    payees = {}
    for p, got in by.items():
        top, n = Counter(got).most_common(1)[0]
        payees[p] = {"rows": len(got), "labels": top, "share": n / len(got),
                     "values": [{g[i] for g in got} for i in range(len(labels))],
                     "clear": len(got) >= clear.get("rows", 2) and n / len(got) >= clear.get("share", 1.0)}
    return {"payees": payees, "vocab": vocab, "labels": labels}


def _named_labels(text: str, vocab: dict) -> dict[str, set[str]]:
    """The label values a lesson names, per label column, longest first so "Gas & Electric" isn't read as a part."""
    out, rest = {}, _squash(text)
    for lb, values in vocab.items():
        out[lb] = set()
        for v in values:
            if len(_squash(v)) >= 3 and _squash(v) in rest:
                out[lb].add(v)
                rest = rest.replace(_squash(v), " ")
    return out


def _payees_in(text: str, payees: dict, vocab: dict) -> list[str]:
    """The payees a lesson names, leaving out its label names ("Management Fees" the category isn't the payee
    "Management Fee"); the most specific only ("zelle payment to a b" over a payee "a" alone)."""
    for values in vocab.values():
        for v in values:
            text = re.sub(re.escape(v), " ", text, flags=re.I)
    hit = [p for p in payees if named_in(text, p)]
    return [p for p in hit if not any(q != p and _marks(p) < _marks(q) for q in hit)]


def grade(lessons: list[str], history: dict, period: dict, spec: dict) -> dict:
    """One learner's lessons: each rule (a lesson naming a payee and labels) judged against the whole history, and
    the clear payees of the period it kept a rule for."""
    min_rows, holds = (spec.get("clear") or {}).get("rows", 2), spec.get("holds", 0.8)
    judged, wrong, n_wrong, found = 0, [], 0, set()
    for text in lessons:
        named = _named_labels(text, history["vocab"])
        if not any(named.values()):
            continue                              # names no label: not a labeling rule
        hedged = any(h in f" {text.lower()} " for h in HEDGES) or bool(RATE.search(text))
        named_payees = _payees_in(text, history["payees"], history["vocab"])
        for p in named_payees:
            info = history["payees"][p]
            if info["rows"] < min_rows:
                continue                          # too few rows to say
            # a lesson over many payees names finer labels for some of them: only the broadest is held to each
            cols = list(zip(history["labels"], info["labels"], info["values"]))[:1 if len(named_payees) > 2 else None]
            labels_ok = all(not named[lb] or (top in named[lb] if top else True) or
                            (hedged and named[lb] & vals) for lb, top, vals in cols)
            ok = labels_ok and (info["share"] >= holds or hedged)
            judged += 1
            if not ok:
                n_wrong += 1
                if len(wrong) < SAMPLE:
                    wrong.append(f"{p} ({info['share']:.0%} {' / '.join(x for x in info['labels'] if x)}): "
                                 f"{text[:140]}")
        for p in _payees_in(text, period["payees"], history["vocab"]):
            info = period["payees"][p]
            if info["clear"] and all(not top or top in named[lb]
                                     for lb, top in zip(period["labels"], info["labels"])):
                found.add(p)
    clear = [p for p, i in period["payees"].items() if i["clear"]]
    return {"judged": judged, "right": judged - n_wrong, "wrong": wrong,
            "clear": len(clear), "found": len(found & set(clear)),
            "missed": sorted(set(clear) - found)[:SAMPLE * 2]}


def lessons_by_learner(run_id: str) -> dict[str, list[str]]:
    """What each learner subagent of the run kept, by its ref (hidden or replaced lessons too: they were kept)."""
    out = {s["ref"]: [] for s in robin.subagents(run_id) if s["type"] == "learner" and s["status"] != "refused"}
    for r in robin.lessons(run_id):
        if r["source"] in out:
            out[r["source"]].append(str(r["lesson"] or ""))
    return out


def export_rows(spec: dict) -> tuple[list[dict], str]:
    f = robin.latest_download(**spec["from"])
    if not f or not Path(f["path"]).is_file():
        return [], f"no export matching {spec['from']}"
    return list(csv.DictReader(io.StringIO(Path(f["path"]).read_text(encoding="utf-8-sig")))), f["name"]


def score(spec: dict, run_id: str) -> dict:
    """Each learner of the run graded, for check.py to turn into items."""
    rows, source = export_rows(spec)
    if not rows:
        return {"source": source, "error": source, "learners": {}}
    history, period = truth(rows, spec), truth(rows, spec, spec.get("period"))
    return {"source": source, "clear": sum(i["clear"] for i in period["payees"].values()),
            "learners": {ref: {"kept": len(ls), **grade(ls, history, period, spec)}
                         for ref, ls in lessons_by_learner(run_id).items()}}

"""Timelines: one small line chart per metric (or per case), runs in time order left to right. Drawn as inline SVG
on the server, in the dashboard's colors; each point links to its case run and names its value on hover. The table
beside them holds the same numbers."""

from html import escape

# (key, title, what lower or higher means). Each is read from a case run's metrics.
METRICS = [
    ("check", "Score: the share of the case's checks that pass", "higher is better"),
    ("path", "Path: milestones reached in order", "higher is better"),
    ("steps_path", "Steps to use: milestones in the steps readers and writers report", "higher is better"),
    ("browser_steps", "Browser actions", "lower is better"),
    ("repeated_steps", "Repeated actions", "lower is better"),
    ("failed_steps", "Failed actions", "lower is better"),
    ("loop_warnings", "Loop warnings", "lower is better"),
    ("minutes", "Minutes", "lower is better"),
    ("tokens", "Tokens", "lower is better"),
    ("turns", "Coordinator turns", "lower is better"),
    ("subagents", "Subagents", "lower is better"),
    ("questions", "Questions asked", "fewer is better"),
]
TITLES = {k: t for k, t, _ in METRICS}


def value(m: dict | None, key: str) -> float | None:
    m = m or {}
    if key == "check":
        c = m.get("check") or {}
        return c.get("score")
    if key in ("path", "steps_path"):
        p = m.get(key) or {}
        return round(100 * p["in_order"] / p["total"]) if p.get("total") else None
    if key == "minutes":
        return round(m["seconds"] / 60, 1) if m.get("seconds") else None
    v = m.get(key)
    return v if isinstance(v, (int, float)) else None


def show(key: str, v: float | None) -> str:
    if v is None:
        return "–"
    if key in ("check", "path", "steps_path"):
        return f"{v:.0f}%"
    if key == "tokens":
        return f"{v / 1e6:.2f}M" if v >= 1e6 else f"{v / 1e3:.0f}k"
    return f"{v:g}"


def _top(hi: float) -> float:
    """A round top for the axis, at or above the highest value."""
    if hi <= 0:
        return 1
    for step in (1, 2, 2.5, 5, 10):
        for mag in (10 ** k for k in range(0, 9)):
            if step * mag >= hi:
                return step * mag
    return hi


def line(key: str, points: list[dict], w: int = 320, h: int = 120) -> str:
    """points: [{"x": label, "y": number or None, "href": link, "tip": text}], oldest first. A gap where a run has
    no value."""
    pad_l, pad_r, pad_t, pad_b = 8, 44, 14, 22
    ys = [p["y"] for p in points if p["y"] is not None]
    if not ys:
        return f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="no values yet"><text x="{pad_l}" ' \
               f'y="{h / 2}" class="ax">no values yet</text></svg>'
    top = 100 if key in ("check", "path", "steps_path") else _top(max(ys))
    n = len(points)
    X = lambda i: pad_l + (w - pad_l - pad_r) * (i / (n - 1) if n > 1 else 0.5)
    Y = lambda v: pad_t + (h - pad_t - pad_b) * (1 - v / top)
    last_y = Y(next(p["y"] for p in reversed(points) if p["y"] is not None)) - 8   # where the last value's label sits
    parts = [f'<line x1="{pad_l}" x2="{w - pad_r}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" class="base"/>',
             f'<line x1="{pad_l}" x2="{w - pad_r}" y1="{Y(top):.1f}" y2="{Y(top):.1f}" class="grid"/>']
    for v in (top, 0):   # the axis's ends, unless the last value's label is in the way
        if abs(Y(v) - last_y) > 13:
            parts.append(f'<text x="{w - pad_r + 6}" y="{Y(v) + 4:.1f}" class="ax">{escape(show(key, v))}</text>')
    seg = []
    for i, p in enumerate(points):
        if p["y"] is None:
            if len(seg) > 1:
                parts.append(f'<polyline points="{" ".join(seg)}" class="ln"/>')
            seg = []
            continue
        seg.append(f"{X(i):.1f},{Y(p['y']):.1f}")
    if len(seg) > 1:
        parts.append(f'<polyline points="{" ".join(seg)}" class="ln"/>')
    for i, p in enumerate(points):
        if p["y"] is None:
            continue
        tip = escape(f"{p['x']}: {show(key, p['y'])}" + (f" · {p['tip']}" if p.get("tip") else ""))
        dot = (f'<circle cx="{X(i):.1f}" cy="{Y(p["y"]):.1f}" r="12" class="hit"/>'
               f'<circle cx="{X(i):.1f}" cy="{Y(p["y"]):.1f}" r="4" class="pt"/>')
        parts.append(f'<a href="{escape(p["href"])}"><title>{tip}</title>{dot}</a>' if p.get("href")
                     else f"<g><title>{tip}</title>{dot}</g>")
    last = next(((i, p) for i, p in reversed(list(enumerate(points))) if p["y"] is not None))
    parts.append(f'<text x="{X(last[0]):.1f}" y="{Y(last[1]["y"]) - 8:.1f}" text-anchor="middle" class="val">'
                 f'{escape(show(key, last[1]["y"]))}</text>')
    parts.append(f'<text x="{pad_l}" y="{h - 4}" class="ax">{escape(points[0]["x"])}</text>')
    if n > 1:
        parts.append(f'<text x="{w - pad_r}" y="{h - 4}" text-anchor="end" class="ax">{escape(points[-1]["x"])}</text>')
    label = escape(f"{TITLES.get(key, key)}: " + ", ".join(f"{p['x']} {show(key, p['y'])}" for p in points))
    return f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{label}">{"".join(parts)}</svg>'

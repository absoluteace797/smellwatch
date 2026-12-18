"""Plain-text and JSON renderers."""
from __future__ import annotations

import json
from dataclasses import asdict

from .analysis import DiffResult, LedgerEntry, trend_label
from .config import Config
from .friction import Friction


def _fmt_pts(n: float) -> str:
    return f"{n:+.0f}" if float(n).is_integer() else f"{n:+.1f}"


def render_diff(d: DiffResult) -> str:
    if not d.by_category and not d.total:
        return "This change added: +0 smell points"
    parts = ", ".join(f"{c.replace('_', ' ')} {n:+d}" for c, n in
                      sorted(d.by_category.items(), key=lambda kv: -abs(kv[1])))
    return f"This change added: {_fmt_pts(d.total)} smell points ({parts})"


def render_friction(f: Friction) -> str:
    lines = [f"Integration friction risk: {f.level} ({f.score:.0f}/100)"]
    if f.rework_rounds:
        n = f.rework_rounds
        lines.append(f"  Likely {n} round{'s' if n > 1 else ''} of rework ({' + '.join(f.rework_causes)})")
    for r in f.reasons:
        lines.append(f"  - {r}")
    return "\n".join(lines)


def render_ledger(entries: list[LedgerEntry], cfg: Config, subtitle: str = "") -> str:
    head = f"SmellWatch Report — last {cfg.window_days} days" + (f" ({subtitle})" if subtitle else "")
    rule = "─" * 78
    if not entries:
        return (f"{head}\n{rule}\nNo modules with enough data yet "
                f"(need >= {cfg.min_loc} LOC and some history).\n{rule}")
    w = max(18, min(34, max(len(e.module) for e in entries) + 2))
    cols = f"{'Module':<{w}}{'Smell Density':<16}{'Trend':<12}{'Risk':<6}Forecast"
    rows = [f"{e.module:<{w}}{e.density:>5.1f} / KLOC    {trend_label(e):<12}{e.risk:>3.0f}   {e.forecast}"
            for e in entries]
    return "\n".join([head, rule, cols, *rows, rule])


def to_json(**parts) -> str:
    def default(o):
        try:
            return asdict(o)
        except TypeError:
            return str(o)
    return json.dumps(parts, indent=2, default=default)

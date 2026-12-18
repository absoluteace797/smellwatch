"""Diff (smell increment), trend (module deterioration) and predict (comprehension decay)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import git, store
from .config import CATEGORIES, Config
from .scan import FileRec, scan_files

DAY = 86400


# ------------------------------------------------------------------ module grouping
def module_of(path: str, depth: int) -> str:
    if depth <= 0:
        return path
    parts = path.split("/")[:-1]
    return "/".join(parts[:depth]) + "/" if parts else "./"


def points(smells: dict[str, int], cfg: Config) -> float:
    return sum(n * cfg.weight(cat) for cat, n in smells.items())


# ------------------------------------------------------------------ 1. diff
@dataclass
class DiffResult:
    base: str | None
    head: str
    by_category: dict[str, int] = field(default_factory=dict)
    by_module: dict[str, float] = field(default_factory=dict)
    by_file: dict[str, float] = field(default_factory=dict)
    total: float = 0.0
    changed_files: list[str] = field(default_factory=list)


def diff_range(root: Path, cfg: Config, base: str | None, head: str) -> DiffResult:
    """Net smell increment between two commits, measured on the files the range touched."""
    changed = git.changed_files(root, base, head)
    paths = list(changed)
    before = scan_files(root, base, [p for p in paths if changed[p] != "A"], cfg) if base else {}
    after = scan_files(root, head, [p for p in paths if changed[p] != "D"], cfg)
    res = DiffResult(base=base, head=head)
    cats: dict[str, int] = {}
    for p in set(before) | set(after):
        b = before.get(p, FileRec(0, 0, 0, {})).smells
        a = after.get(p, FileRec(0, 0, 0, {})).smells
        delta = {c: a.get(c, 0) - b.get(c, 0) for c in set(a) | set(b)}
        pts = points(delta, cfg)
        for c, n in delta.items():
            if n:
                cats[c] = cats.get(c, 0) + n
        if pts:
            res.by_file[p] = pts
            m = module_of(p, cfg.module_depth)
            res.by_module[m] = res.by_module.get(m, 0.0) + pts
    res.by_category = {c: cats[c] for c in CATEGORIES if cats.get(c)}
    res.total = sum(cfg.weight(c) * n for c, n in res.by_category.items())
    res.changed_files = sorted(p for p in paths if p in after or p in before)
    return res


# ------------------------------------------------------------------ history replay
@dataclass
class ModStats:
    loc: int = 0
    comments: int = 0
    cx: int = 0
    smells: float = 0.0     # weighted smell points


@dataclass
class Snapshot:
    sha: str
    ts: int
    subject: str
    total: float
    by_category: dict[str, int]
    modules: dict[str, ModStats]
    churn: dict[str, int]    # module -> lines churned by this commit


def build_history(conn, cfg: Config) -> list[Snapshot]:
    state: dict[str, FileRec] = {}
    snaps: list[Snapshot] = []
    for sha, ts, _author, subject in store.commits(conn):
        smells_by_path = store.smell_rows(conn, sha)
        churn: dict[str, int] = {}
        for path, loc, comments, cx, ch, deleted in store.file_rows(conn, sha):
            m = module_of(path, cfg.module_depth)
            churn[m] = churn.get(m, 0) + (ch or 0)
            if deleted:
                state.pop(path, None)
            else:
                state[path] = FileRec(loc, comments, cx, smells_by_path.get(path, {}))
        mods: dict[str, ModStats] = {}
        cats: dict[str, int] = {}
        for path, rec in state.items():
            ms = mods.setdefault(module_of(path, cfg.module_depth), ModStats())
            ms.loc += rec.loc
            ms.comments += rec.comments
            ms.cx += rec.cx
            ms.smells += points(rec.smells, cfg)
            for c, n in rec.smells.items():
                cats[c] = cats.get(c, 0) + n
        snaps.append(Snapshot(sha, ts, subject, sum(m.smells for m in mods.values()), cats, mods, churn))
    return snaps


def commit_increments(snaps: list[Snapshot]) -> list[tuple[Snapshot, float]]:
    """Net smell-point change introduced by each commit."""
    out, prev = [], 0.0
    for s in snaps:
        out.append((s, s.total - prev))
        prev = s.total
    return out


# ------------------------------------------------------------------ 2+3. trend & predict
def _sat(x: float, k: float) -> float:
    """Saturating map of a non-negative value into [0, 1): 0 -> 0, k -> 0.5."""
    return x / (x + k) if x > 0 else 0.0


DEFAULT_SCALES = {"density": 25.0, "complexity": 20.0, "churn": 1.0}


def risk_score(density: float, cx_density: float, comment_cov: float, churn_rate: float,
               weights: dict[str, float], scales: dict[str, float] | None = None) -> float:
    """Comprehension-risk score in [0, 100]. Higher = harder for a human to safely change.

    density      smell points per KLOC            (default k = 25)
    cx_density   decision points per 100 code LOC (k = 20)
    comment_cov  comments / (code + comments)     (risk falls to 0 at 20% coverage)
    churn_rate   lines churned in last 30d / LOC  (k = 1.0)
    """
    k = {**DEFAULT_SCALES, **(scales or {})}
    parts = {
        "density": _sat(density, k["density"]),
        "complexity": _sat(cx_density, k["complexity"]),
        "comments": max(0.0, min(1.0, 1.0 - comment_cov / 0.20)),
        "churn": _sat(churn_rate, k["churn"]),
    }
    total_w = sum(weights.values()) or 1.0
    return 100.0 * sum(weights.get(k, 0) * v for k, v in parts.items()) / total_w


@dataclass
class ModulePoint:
    ts: int
    loc: int
    density: float
    cx_density: float
    comment_cov: float
    churn_rate: float
    risk: float


@dataclass
class LedgerEntry:
    module: str
    loc: int
    density: float
    density_start: float
    change_pct: float | None       # None => module is new in the window
    risk: float
    risk_slope_per_day: float
    days_to_threshold: float | None
    forecast: str
    status: str                    # past | soon | later | stable | unknown


def module_series(snaps: list[Snapshot], cfg: Config, module: str) -> list[ModulePoint]:
    pts = []
    for i, s in enumerate(snaps):
        ms = s.modules.get(module)
        if not ms or ms.loc <= 0:
            continue
        cutoff = s.ts - cfg.window_days * DAY
        churn = sum(x.churn.get(module, 0) for x in snaps[: i + 1] if x.ts > cutoff)
        total = ms.loc + ms.comments
        density = ms.smells / (ms.loc / 1000)
        cx_density = ms.cx / ms.loc * 100
        cov = ms.comments / total if total else 0.0
        churn_rate = churn / ms.loc
        pts.append(ModulePoint(s.ts, ms.loc, density, cx_density, cov, churn_rate,
                               risk_score(density, cx_density, cov, churn_rate, cfg.risk_weights, cfg.scales)))
    return pts


def linear_slope(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den if den else 0.0


def forecast_text(days: float | None, status: str) -> str:
    if status == "past":
        return "Past the 'no one dares to touch' threshold"
    if status == "unknown":
        return "Not enough history"
    if status in ("stable", "later") and days is None:
        return "OK"
    assert days is not None
    if days <= 60:
        return f"Unmaintainable in ~{max(1, round(days / 7))} weeks"
    if days <= 365:
        return f"Needs attention in ~{max(2, round(days / 30))} months"
    return "OK"


def build_ledger(snaps: list[Snapshot], cfg: Config) -> list[LedgerEntry]:
    if not snaps:
        return []
    now = snaps[-1].ts
    start = now - cfg.window_days * DAY
    modules = {m for s in snaps for m in s.modules}
    entries: list[LedgerEntry] = []
    for m in modules:
        series = module_series(snaps, cfg, m)
        if not series:
            continue
        last = series[-1]
        if last.loc < cfg.min_loc or last.ts < now - cfg.window_days * DAY:
            continue                                   # tiny or deleted/untouched-and-gone
        win = [p for p in series if p.ts >= start]
        base_pt = next((p for p in reversed(series) if p.ts <= start), None)
        first = base_pt or (win[0] if win else last)
        if first is last:
            change = 0.0
        elif first.density == 0:
            change = 0.0 if last.density == 0 else None   # None => smells appeared from a clean start
        else:
            change = (last.density / first.density - 1) * 100
        fit = ([base_pt] if base_pt else []) + win
        enough = len(fit) >= 3 and (fit[-1].ts - fit[0].ts) >= 5 * DAY
        if not enough:
            status, slope, days = "unknown", 0.0, None
        else:
            slope = linear_slope([(p.ts - fit[0].ts) / DAY for p in fit], [p.risk for p in fit])
            if last.risk >= cfg.threshold:
                status, days = "past", 0.0
            elif slope > 0.05:
                days = (cfg.threshold - last.risk) / slope
                status = "soon" if days <= 365 else "later"
                if days > 365:
                    days = None
            else:
                status, days = "stable", None
        entries.append(LedgerEntry(m, last.loc, last.density, first.density, change, last.risk,
                                   slope, days, forecast_text(days, status), status))
    order = {"past": 0, "soon": 1, "unknown": 3, "later": 2, "stable": 2}
    entries.sort(key=lambda e: (order[e.status], e.days_to_threshold if e.days_to_threshold is not None else 1e9,
                                -e.risk))
    return entries


def trend_label(e: LedgerEntry) -> str:
    if e.status == "unknown":
        return "n/a"          # not enough history to call a direction
    if e.change_pct is None:
        return "↑ new smells"
    if abs(e.change_pct) < 15:
        return "→ stable"
    arrow = "↑" if e.change_pct > 0 else "↓"
    return f"{arrow} {e.change_pct:+.0f}%"

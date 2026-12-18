"""Collect: turn git history + linter output into stored per-commit measurements."""
from __future__ import annotations

import os
import tempfile
from collections import Counter
from pathlib import Path
from typing import Callable, NamedTuple

from . import git, linters, metrics, store
from .config import Config


class FileRec(NamedTuple):
    loc: int
    comments: int
    cx: int
    smells: dict  # category -> count


def is_excluded(path: str, cfg: Config) -> bool:
    return any(path.startswith(e) or f"/{e}" in f"/{path}" for e in cfg.exclude)


def is_source(path: str, cfg: Config) -> bool:
    return linters.language_of(path) is not None and not is_excluded(path, cfg)


def _link_node_modules(src_root: Path, tmp_root: Path) -> None:
    """ESLint needs the project's installed shared configs/plugins; reuse them via a symlink if possible."""
    nm = src_root / "node_modules"
    if nm.is_dir() and not (tmp_root / "node_modules").exists():
        try:
            os.symlink(nm, tmp_root / "node_modules", target_is_directory=True)
        except (OSError, NotImplementedError):
            pass          # e.g. Windows without symlink rights: ESLint may then fail loudly, never silently


def scan_files(root: Path, sha: str, paths: list[str], cfg: Config) -> dict[str, FileRec]:
    """Lint + measure `paths` as they exist at `sha`. Paths missing at `sha` are skipped."""
    paths = [p for p in paths if is_source(p, cfg)]
    if not paths:
        return {}
    with tempfile.TemporaryDirectory(prefix="smellwatch-") as tmp:
        tmp_root = Path(tmp)
        git.export_tree(root, sha, tmp_root)
        _link_node_modules(root, tmp_root)
        present = [p for p in paths if (tmp_root / p).is_file()]
        issues = linters.lint(tmp_root, present, linters.resolve_linters(cfg.linters), cfg.ruff_args)
        by_file: dict[str, Counter] = {p: Counter() for p in present}
        for iss in issues:
            if iss.path in by_file:
                by_file[iss.path][iss.category] += 1
        result = {}
        for p in present:
            m = metrics.compute(p, (tmp_root / p).read_text(encoding="utf-8", errors="ignore"))
            result[p] = FileRec(m.loc, m.comments, m.cx, dict(by_file[p]))
        return result


def collect(root: Path, cfg: Config, conn, rev: str = "HEAD", since: str | None = None,
            max_commits: int | None = None, every: int = 1,
            progress: Callable[[str], None] | None = None) -> int:
    """Scan new commits (first-parent line of `rev`). Returns how many commits were added."""
    say = progress or (lambda _m: None)
    history = git.list_commits(root, rev, since=since, max_count=max_commits)
    if every > 1:
        sampled = history[::every]
        if history and sampled[-1] != history[-1]:
            sampled.append(history[-1])      # always keep the tip
        history = sampled
    if not history:
        everything = git.list_commits(root, rev)
        if everything:
            oldest = __import__("datetime").datetime.fromtimestamp(everything[0].ts).date()
            say(f"No commits found in this window: {rev} has {len(everything)} commit(s), "
                f"oldest {oldest}. Try a longer --since, or omit it.")
        else:
            say(f"No commits found on {rev}.")
    done = store.scanned_shas(conn)
    prev = store.last_scanned(conn)
    added = 0
    for i, c in enumerate(history, 1):
        if c.sha in done:
            prev = c.sha
            continue
        say(f"[{i}/{len(history)}] {c.sha[:8]} {c.subject[:60]}")
        changed = git.changed_files(root, prev, c.sha)
        churn = git.numstat(root, prev, c.sha)
        src_changed = {p: s for p, s in changed.items() if is_source(p, cfg)}
        recs = scan_files(root, c.sha, [p for p, s in src_changed.items() if s != "D"], cfg)
        file_rows, smell_rows = [], []
        for p, st in src_changed.items():
            ch = sum(churn.get(p, (0, 0)))
            if st == "D" or p not in recs:
                file_rows.append((p, 0, 0, 0, ch, 1))
            else:
                r = recs[p]
                file_rows.append((p, r.loc, r.comments, r.cx, ch, 0))
                smell_rows += [(p, cat, n) for cat, n in r.smells.items()]
        store.save_commit(conn, c, file_rows, smell_rows)
        prev = c.sha
        added += 1
    return added

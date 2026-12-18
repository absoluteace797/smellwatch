"""Integration friction: will this change need non-functional rework (style, tests, docs)?

Heuristics, deliberately transparent. Three signals, each scored 0..1:
  tests  changed source files with no matching touched test file (weighted by lines added)
  docs   new public functions/classes that carry no docstring / doc comment
  style  new naming+style smells per 100 added lines in the files the change touched
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import git
from .analysis import DiffResult
from .config import Config
from .linters import language_of
from .scan import is_source

WEIGHTS = {"tests": 0.40, "docs": 0.30, "style": 0.30}
TRIGGER = 0.40


def is_test_path(path: str) -> bool:
    p = path.lower()
    name = p.rsplit("/", 1)[-1]
    parts = p.split("/")[:-1]
    return (any(x in ("test", "tests", "__tests__", "spec", "specs") for x in parts)
            or name.startswith("test_") or re.search(r"(_test|\.test|\.spec|_spec)\.", name) is not None)


UNTESTED_DIRS = {"settings", "config", "docs", "doc", "examples", "example", "scripts", "tools", "benchmarks", "migrations", "fixtures"}
UNTESTED_FILES = {"conf.py", "setup.py", "conftest.py", "manage.py", "__init__.py", "__main__.py", "wsgi.py",
                  "asgi.py", "apps.py", "admin.py", "urls.py"}


def needs_tests(path: str) -> bool:
    """Docs, examples, config and framework glue are not expected to ship with their own tests."""
    parts = path.split("/")
    return not (set(parts[:-1]) & UNTESTED_DIRS or parts[-1] in UNTESTED_FILES
                or parts[-1].startswith(("settings", "config.")))


def _stem(path: str) -> str:
    name = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    name = re.sub(r"^test_|_test$|\.test$|\.spec$|_spec$", "", name)
    return re.sub(r"\.(test|spec)$", "", name)


def _public_defs_py(text: str) -> dict[str, bool]:
    """qualified public def/class name -> has docstring"""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    out: dict[str, bool] = {}

    def visit(node, prefix=""):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = prefix + ch.name
                if not ch.name.startswith("_"):
                    out[q] = ast.get_docstring(ch) is not None
                if isinstance(ch, ast.ClassDef):
                    visit(ch, q + ".")
    visit(tree)
    return out


_JS_EXPORT = re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let)\s+([A-Za-z_$][\w$]*)")


def _public_defs_js(text: str) -> dict[str, bool]:
    lines = text.splitlines()
    out = {}
    for i, line in enumerate(lines):
        m = _JS_EXPORT.match(line)
        if m:
            prev = lines[i - 1].strip() if i else ""
            out[m.group(1)] = prev.startswith(("//", "/*", "*", "*/"))
    return out


def public_defs(path: str, text: str | None) -> dict[str, bool]:
    if text is None:
        return {}
    lang = language_of(path)
    return _public_defs_py(text) if lang == "python" else _public_defs_js(text) if lang == "js" else {}


@dataclass
class Friction:
    score: float
    level: str
    components: dict[str, float]
    reasons: list[str]
    rework_rounds: int
    rework_causes: list[str] = field(default_factory=list)


def score_friction(root: Path, cfg: Config, base: str | None, head: str, diff: DiffResult) -> Friction:
    changed = git.changed_files(root, base, head)
    stats = git.numstat(root, base, head)
    src = {p: s for p, s in changed.items() if s != "D" and is_source(p, cfg) and not is_test_path(p)}
    tests = [p for p, s in changed.items() if s != "D" and is_source(p, cfg) and is_test_path(p)]
    test_stems = {_stem(t) for t in tests}
    reasons: list[str] = []

    # --- tests
    weighted_total = weighted_missing = 0.0
    missing_files = []
    for p in src:
        added = stats.get(p, (0, 0))[0]
        if added < 5 or not needs_tests(p):
            continue
        weighted_total += added
        if _stem(p) in test_stems:
            continue
        weighted_missing += added * (0.5 if tests else 1.0)
        missing_files.append(p)
    t_score = weighted_missing / weighted_total if weighted_total else 0.0
    if missing_files:
        reasons.append(f"missing tests for {len(missing_files)} changed source file(s): "
                       + ", ".join(missing_files[:3]) + ("…" if len(missing_files) > 3 else ""))

    # --- docs
    new_pub = undocumented = 0
    for p in src:
        before = public_defs(p, git.file_at(root, base, p)) if base and changed[p] != "A" else {}
        after = public_defs(p, git.file_at(root, head, p))
        for name, documented in after.items():
            if name not in before:
                new_pub += 1
                undocumented += 0 if documented else 1
    d_score = undocumented / new_pub if new_pub else 0.0
    if undocumented:
        reasons.append(f"{undocumented} of {new_pub} new public definition(s) have no docstring/doc comment")

    # --- style
    added_lines = sum(stats.get(p, (0, 0))[0] for p in src) or 1
    style_new = max(0, diff.by_category.get("naming", 0)) + max(0, diff.by_category.get("style", 0))
    rate = style_new / added_lines * 100
    s_score = min(1.0, rate / 6.0)
    if style_new:
        reasons.append(f"{style_new} new naming/style smell(s) ({rate:.1f} per 100 added lines)")

    comps = {"tests": round(t_score, 2), "docs": round(d_score, 2), "style": round(s_score, 2)}
    score = 100 * sum(WEIGHTS[k] * v for k, v in comps.items())
    level = "Low" if score < 20 else "Medium" if score < 50 else "High"
    causes = [{"style": "style", "tests": "missing tests", "docs": "missing docs"}[k]
              for k, v in comps.items() if v >= TRIGGER]
    return Friction(round(score, 1), level, comps, reasons, min(3, len(causes)), causes)

"""Linter adapters. SmellWatch aggregates existing linter output; it does not invent smells.

Every adapter turns a linter's findings into `Issue(path, rule, category)`.
A tiny `builtin` adapter exists only so the tool works out of the box (and for tests).
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

LANG_BY_EXT = {".py": "python", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js",
               ".ts": "js", ".tsx": "js", ".go": "other", ".java": "other", ".rb": "other",
               ".rs": "other", ".c": "other", ".cc": "other", ".cpp": "other", ".h": "other",
               ".cs": "other", ".php": "other", ".kt": "other", ".swift": "other"}


def language_of(path: str) -> str | None:
    return LANG_BY_EXT.get(Path(path).suffix.lower())


class LinterError(RuntimeError):
    """A linter crashed or produced unreadable output. Never degrade this to 'zero smells'."""


def _fail(name: str, p: subprocess.CompletedProcess) -> LinterError:
    detail = " | ".join(x.strip() for x in ((p.stderr or "") + "\n" + (p.stdout or "")).splitlines() if x.strip())[:400]
    return LinterError(f"{name} failed (exit {p.returncode}): {detail or 'no output'}")


class Issue(NamedTuple):
    path: str
    rule: str
    category: str


# --------------------------------------------------------------------------- ruff
RUFF_SELECT = "E,W,F,C901,N,D101,D102,D103,PLR,B,SIM,ARG,RET,PERF"
RUFF_IGNORE = "E501,PLR2004"


def ruff_category(code: str) -> str:
    if code == "C901" or code in {"PLR0911", "PLR0912", "PLR0913", "PLR0915", "PLR0917", "PLR1702"}:
        return "complexity"
    if code.startswith("N"):
        return "naming"
    if code.startswith("D"):
        return "docs"
    if code in {"F401", "F841", "F811"} or code.startswith("ARG"):
        return "dead_code"
    if code.startswith("B") or code.startswith("F"):
        return "error_prone"
    if code.startswith(("E", "W")):
        return "style"
    return "design"


def run_ruff(root: Path, files: list[str], extra: list[str]) -> list[Issue]:
    exe = shutil.which("ruff")
    if not exe or not files:
        return []
    cmd = [exe, "check", "--isolated", "--no-cache", "--exit-zero", "--output-format", "json",
           "--select", RUFF_SELECT, "--ignore", RUFF_IGNORE,
           "--config", "lint.mccabe.max-complexity = 10", *extra, *files]
    p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        items = json.loads(p.stdout or "[]")
    except json.JSONDecodeError:
        raise _fail("ruff", p) from None
    out = []
    for it in items:
        code = it.get("code") or "SYNTAX"
        rel = _rel(it["filename"], root)
        out.append(Issue(rel, code, ruff_category(code)))
    return out


# ------------------------------------------------------------------------- pylint
def pylint_category(msg_id: str, symbol: str) -> str:
    if msg_id == "R0801":
        return "duplication"
    if msg_id in {"R0911", "R0912", "R0913", "R0914", "R0915", "R0916", "R0917", "R1702"}:
        return "complexity"
    if msg_id in {"C0103", "C0102", "C0104", "C0144", "C0145"}:
        return "naming"
    if msg_id in {"C0115", "C0116"}:
        return "docs"
    if msg_id in {"W0611", "W0612", "W0613", "W0614", "W0641", "W0107"}:
        return "dead_code"
    if msg_id[0] == "C":
        return "style"
    if msg_id[0] in {"W", "E"}:
        return "error_prone"
    return "design"


def run_pylint(root: Path, files: list[str]) -> list[Issue]:
    if not files or not (shutil.which("pylint") or _has_module("pylint")):
        return []
    cmd = [sys.executable, "-m", "pylint", "--output-format=json", "--jobs=1",
           "--disable=import-error,no-name-in-module,missing-module-docstring,fatal,"
           "line-too-long,wrong-import-position,ungrouped-imports,useless-suppression",
           *files]
    p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        items = json.loads(p.stdout or "[]")
    except json.JSONDecodeError:
        raise _fail("pylint", p) from None
    return [Issue(_rel(it["path"], root), it["message-id"],
                  pylint_category(it["message-id"], it["symbol"])) for it in items]


# ------------------------------------------------------------------------- eslint
ESLINT_CONFIGS = ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts",
                  ".eslintrc", ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.json",
                  ".eslintrc.yml", ".eslintrc.yaml")


def eslint_category(rule: str | None) -> str:
    r = rule or ""
    if r in {"complexity", "max-depth", "max-lines", "max-lines-per-function", "max-nested-callbacks",
             "max-params", "max-statements", "sonarjs/cognitive-complexity"}:
        return "complexity"
    if r in {"camelcase", "id-match", "id-length", "new-cap", "@typescript-eslint/naming-convention"}:
        return "naming"
    if r.startswith(("jsdoc/", "require-jsdoc", "valid-jsdoc")):
        return "docs"
    if "unused" in r or r in {"no-unreachable", "no-empty"}:
        return "dead_code"
    if r.startswith(("no-dupe", "sonarjs/no-duplicate", "sonarjs/no-identical")):
        return "duplication"
    if r in {"eqeqeq", "no-undef", "no-console", "no-eval", "no-unsafe-finally"} or r.startswith("no-"):
        return "error_prone"
    if r.startswith(("indent", "quotes", "semi", "comma", "space", "prettier", "@stylistic")) or r == "":
        return "style"
    return "design"


def uses_flat_config(root: Path) -> bool:
    return any((root / c).exists() for c in ESLINT_CONFIGS if c.startswith("eslint.config"))


def has_eslint_config(root: Path) -> bool:
    if any((root / c).exists() for c in ESLINT_CONFIGS):
        return True
    pj = root / "package.json"
    return pj.exists() and '"eslintConfig"' in pj.read_text(encoding="utf-8", errors="ignore")


def run_eslint(root: Path, files: list[str]) -> list[Issue]:
    exe = shutil.which("eslint")
    if not exe or not files or not has_eslint_config(root):
        return []
    env = dict(os.environ)
    if not uses_flat_config(root):
        env["ESLINT_USE_FLAT_CONFIG"] = "false"       # legacy .eslintrc / package.json config
    p = subprocess.run([exe, "-f", "json", "--no-error-on-unmatched-pattern", *files], cwd=root, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        data = json.loads(p.stdout or "[]")
    except json.JSONDecodeError:
        raise _fail("eslint", p) from None
    if p.returncode not in (0, 1):                     # 2 = crash / bad config
        raise _fail("eslint", p)
    out = []
    for f in data:
        rel = _rel(f["filePath"], root)
        for m in f.get("messages", []):
            out.append(Issue(rel, m.get("ruleId") or "parse-error", eslint_category(m.get("ruleId"))))
    return out


# ------------------------------------------------------------------------ builtin
DUP_WINDOW = 6


def _norm_lines(text: str) -> list[tuple[int, str]]:
    out = []
    for i, line in enumerate(text.splitlines()):
        s = line.strip()
        if len(s) > 3 and not s.startswith(("#", "//", "*", "/*", "import ", "from ", "}", ")", "]")):
            out.append((i, s))
    return out


def _dup_issues(root: Path, targets: list[str]) -> list[Issue]:
    """Flag 6-line windows that also occur elsewhere in the tree (one issue per duplicated window)."""
    seen: dict[int, set[tuple[str, int]]] = {}
    per_file: dict[str, list[tuple[int, int]]] = {}
    for p in root.rglob("*"):
        if not p.is_file() or language_of(p.name) is None:
            continue
        rel = p.relative_to(root).as_posix()
        if rel.startswith(("node_modules/", ".git/", ".venv/")):
            continue
        try:
            lines = _norm_lines(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
        hashes = []
        for k in range(len(lines) - DUP_WINDOW + 1):
            h = hash(tuple(s for _, s in lines[k:k + DUP_WINDOW]))
            hashes.append((k, h))
            seen.setdefault(h, set()).add((rel, k))
        per_file[rel] = hashes
    out = []
    tset = set(targets)
    for rel, hashes in per_file.items():
        if rel not in tset:
            continue
        last_flagged = -DUP_WINDOW
        for k, h in hashes:
            if len(seen[h]) > 1 and k - last_flagged >= DUP_WINDOW:
                out.append(Issue(rel, "duplicate-block", "duplication"))
                last_flagged = k
    return out


DECISION_NODES = (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.IfExp, ast.AsyncFor,
                  ast.comprehension, ast.Assert)


def decision_points(node: ast.AST) -> int:
    n = 0
    for sub in ast.walk(node):
        if isinstance(sub, DECISION_NODES):
            n += 1
        elif isinstance(sub, ast.BoolOp):
            n += len(sub.values) - 1
        elif hasattr(ast, "match_case") and isinstance(sub, ast.match_case):
            n += 1
    return n


def _max_depth(node: ast.AST, depth: int = 0) -> int:
    nest = (ast.If, ast.For, ast.While, ast.Try, ast.With, ast.AsyncFor, ast.AsyncWith)
    best = depth
    for child in ast.iter_child_nodes(node):
        best = max(best, _max_depth(child, depth + 1 if isinstance(child, nest) else depth))
    return best


_SNAKE = re.compile(r"^_{0,2}[a-z][a-z0-9_]*_{0,2}$")
_CAMEL = re.compile(r"^_?[A-Z][A-Za-z0-9]*$")


def _python_ast_issues(rel: str, text: str) -> list[Issue]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return [Issue(rel, "syntax-error", "error_prone")]
    out: list[Issue] = []
    imported: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                if a.name != "*":
                    imported[(a.asname or a.name).split(".")[0]] = node.lineno
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_") and ast.get_docstring(node) is None:
                out.append(Issue(rel, "missing-docstring", "docs"))
            if not _SNAKE.match(node.name):
                out.append(Issue(rel, "bad-function-name", "naming"))
            nargs = len(node.args.args) + len(node.args.kwonlyargs)
            if nargs > 5:
                out.append(Issue(rel, "too-many-args", "complexity"))
            if decision_points(node) > 10:
                out.append(Issue(rel, "complex-function", "complexity"))
            if (node.end_lineno or node.lineno) - node.lineno > 50:
                out.append(Issue(rel, "long-function", "complexity"))
            if _max_depth(node) > 4:
                out.append(Issue(rel, "deep-nesting", "complexity"))
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_") and ast.get_docstring(node) is None:
                out.append(Issue(rel, "missing-docstring", "docs"))
            if not _CAMEL.match(node.name):
                out.append(Issue(rel, "bad-class-name", "naming"))
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            out.append(Issue(rel, "bare-except", "error_prone"))
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    exported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "__all__" for t in n.targets):
            exported |= {e.value for e in ast.walk(n.value) if isinstance(e, ast.Constant)}
    for name in imported:
        if name not in used and name not in exported:
            out.append(Issue(rel, "unused-import", "dead_code"))
    return out


def run_builtin(root: Path, files: list[str], with_dups: bool = True) -> list[Issue]:
    out: list[Issue] = []
    for rel in files:
        if language_of(rel) == "python":
            try:
                out.extend(_python_ast_issues(rel, (root / rel).read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                pass
    if with_dups:
        out.extend(_dup_issues(root, files))
    return out


# ------------------------------------------------------------------------ dispatch
def _rel(path: str, root: Path) -> str:
    p = Path(path)
    try:
        return (p if p.is_absolute() else root / p).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _has_module(name: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(name) is not None


def available_linters() -> dict[str, bool]:
    return {"ruff": bool(shutil.which("ruff")), "pylint": _has_module("pylint"),
            "eslint": bool(shutil.which("eslint")), "builtin": True}


def resolve_linters(names: list[str]) -> list[str]:
    if names != ["auto"]:
        return names
    avail = available_linters()
    chosen = []
    if avail["ruff"]:
        chosen.append("ruff")
    elif avail["pylint"]:
        chosen.append("pylint")
    if avail["eslint"]:
        chosen.append("eslint")
    if not chosen:
        chosen.append("builtin")
    return chosen


def lint(root: Path, files: list[str], linters: list[str], ruff_args: list[str] | None = None) -> list[Issue]:
    """Run the chosen linters over `files` (paths relative to `root`)."""
    py = [f for f in files if language_of(f) == "python"]
    js = [f for f in files if language_of(f) == "js"]
    issues: list[Issue] = []
    for name in linters:
        if name == "ruff":
            issues += run_ruff(root, py, ruff_args or [])
        elif name == "pylint":
            issues += run_pylint(root, py)
        elif name == "eslint":
            issues += run_eslint(root, js)
        elif name == "builtin":
            issues += run_builtin(root, files)
        else:
            raise ValueError(f"unknown linter: {name}")
    # Languages no configured linter covers still get cross-file duplication detection.
    if "builtin" not in linters:
        issues += _dup_issues(root, files)
    return issues

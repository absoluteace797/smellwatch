"""Per-file structural metrics: code lines, comment lines, decision points."""
from __future__ import annotations

import ast
import re
from typing import NamedTuple

from .linters import decision_points, language_of


class FileMetrics(NamedTuple):
    loc: int        # non-blank, non-comment lines
    comments: int   # comment + docstring lines
    cx: int         # decision points (cyclomatic complexity proxy)


_JS_DECISION = re.compile(r"\b(if|for|while|case|catch)\b|&&|\|\|")


def python_metrics(text: str) -> FileMetrics:
    lines = text.splitlines()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return generic_metrics(text, "#")
    doc_lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                    and isinstance(body[0].value.value, str):
                doc_lines.update(range(body[0].lineno, (body[0].end_lineno or body[0].lineno) + 1))
    loc = comments = 0
    for i, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        if s.startswith("#") or i in doc_lines:
            comments += 1
        else:
            loc += 1
    return FileMetrics(loc, comments, decision_points(tree))


def generic_metrics(text: str, line_comment: str = "//") -> FileMetrics:
    loc = comments = cx = 0
    in_block = False
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if in_block:
            comments += 1
            if "*/" in s:
                in_block = False
            continue
        if s.startswith(line_comment) or s.startswith("*"):
            comments += 1
        elif s.startswith("/*"):
            comments += 1
            in_block = "*/" not in s
        else:
            loc += 1
            cx += len(_JS_DECISION.findall(s))
    return FileMetrics(loc, comments, cx)


def compute(path: str, text: str) -> FileMetrics:
    lang = language_of(path)
    if lang == "python":
        return python_metrics(text)
    return generic_metrics(text)

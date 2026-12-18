"""Builds a synthetic repo with 10 weeks of history: auth/ rots, payment/ degrades, api/ stays clean."""
from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path

DAY = 86400
T0 = 1_760_000_000  # fixed epoch so tests are deterministic


def git(root: Path, *args: str, ts: int | None = None) -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")
    if ts:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"{ts} +0000"
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env)


CLEAN = '''
"""{mod} module."""


def {fn}(a, b):
    """Add two numbers."""
    # keep it simple
    return a + b
'''

def messy_function(i: int) -> str:
    """A function with many smells: no docstring, bad name, too many args, deep nesting, bare except."""
    return textwrap.dedent(f'''
    import os

    def BadName{i}(a, b, c, d, e, f):
        try:
            if a:
                for x in b:
                    if x:
                        while c:
                            if d:
                                if e and f or g:
                                    return x
        except:
            pass
        return 0
    ''')


def build(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    for d in ("auth", "payment", "api", "tests"):
        (root / d).mkdir(exist_ok=True)

    def commit(week: float, msg: str) -> None:
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", msg, ts=T0 + int(week * 7 * DAY))

    # week 0: everything clean and documented
    for mod, fn in (("auth", "login"), ("payment", "charge"), ("api", "route")):
        body = CLEAN.format(mod=mod, fn=fn)
        for n in range(100):
            body += f'\n\ndef {fn}_{n}(a, b):\n    """Variant {n}."""\n    # note\n    return a * {n + 1} + b\n'
        (root / mod / "service.py").write_text(body)
    commit(0, "initial import")

    for week in range(1, 11):
        # auth: rots fast (AI dumps messy code, no docs)
        f = root / "auth" / "service.py"
        for k in range(1 if week <= 4 else 3):          # accelerates after week 4
            f.write_text(f.read_text() + messy_function(week * 10 + k))
        # payment: rots slowly
        if week % 2 == 0:
            g = root / "payment" / "service.py"
            g.write_text(g.read_text() + messy_function(week + 200))
        # api: only clean additions
        h = root / "api" / "service.py"
        h.write_text(h.read_text() + f'\n\ndef route_w{week}(a):\n    """Route {week}."""\n    # explained\n    return a + {week}\n')
        commit(week - 0.5, f"week {week}: feature work")
        h.write_text(h.read_text() + f'\n\ndef route_w{week}b(a):\n    """Route {week}b."""\n    # explained\n    return a - {week}\n')
        commit(week, f"week {week}: more feature work")
    return root

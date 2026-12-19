"""smellwatch command line interface."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import __version__, analysis, git, linters, report, scan, store
from .config import Config, load_config
from .friction import score_friction
from .linters import LinterError


def _since(value: str | None) -> str | None:
    if not value:
        return None
    m = re.fullmatch(r"(\d+)([dwmy])", value)
    if m:
        unit = {"d": "days", "w": "weeks", "m": "months", "y": "years"}[m.group(2)]
        return f"{m.group(1)} {unit} ago"
    return value


def _split_range(root: Path, spec: str | None) -> tuple[str | None, str]:
    if spec and ".." in spec:
        a, _, b = spec.partition("..")
        base, head = (a or None), (b or "HEAD")
        return (git.rev_parse(root, base) if base else None), git.rev_parse(root, head)
    head = git.rev_parse(root, spec or "HEAD")
    return git.default_base(root, head), head


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--repo", default=".", help="path inside the git repository (default: .)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--window", type=int, help="trend window in days (default from config: 30)")
    p.add_argument("--depth", type=int, help="module depth: directory levels per module, 0 = per file")


def _setup(args) -> tuple[Path, Config]:
    root = git.repo_root(Path(args.repo).resolve())
    cfg = load_config(root)
    if getattr(args, "window", None):
        cfg.window_days = args.window
    if getattr(args, "depth", None) is not None:
        cfg.module_depth = args.depth
    return root, cfg


def _db(root: Path, cfg: Config):
    return store.connect(root / cfg.db_path)


def _collect(root, cfg, conn, args) -> int:
    since = _since(getattr(args, "since", None)) or None
    n = scan.collect(root, cfg, conn, rev=getattr(args, "rev", "HEAD"), since=since,
                     max_commits=getattr(args, "max_commits", None), every=getattr(args, "every", 1),
                     progress=None if getattr(args, "json", False) else _err)
    return n


def cmd_collect(args) -> int:
    root, cfg = _setup(args)
    with _db(root, cfg) as conn:
        n = _collect(root, cfg, conn, args)
    print(f"Collected {n} new commit(s) into {cfg.db_path} using {', '.join(linters.resolve_linters(cfg.linters))}.")
    return 0


def cmd_diff(args) -> int:
    root, cfg = _setup(args)
    base, head = _split_range(root, args.range)
    d = analysis.diff_range(root, cfg, base, head)
    if args.json:
        print(report.to_json(diff=d))
        return 0
    print(report.render_diff(d))
    top = sorted(d.by_file.items(), key=lambda kv: -abs(kv[1]))[:5]
    for p, pts in top:
        print(f"  {p:<40} {report._fmt_pts(pts)}")
    return 0


def _ledger(root, cfg, args):
    with _db(root, cfg) as conn:
        snaps = analysis.build_history(conn, cfg)
    return snaps, analysis.build_ledger(snaps, cfg)


def cmd_trend(args) -> int:
    root, cfg = _setup(args)
    snaps, ledger = _ledger(root, cfg, args)
    if not snaps:
        _err("No data yet. Run `smellwatch collect` first.")
        return 1
    ledger.sort(key=lambda e: -(e.change_pct if e.change_pct is not None else -1e9))
    print(report.to_json(ledger=ledger) if args.json else report.render_ledger(ledger, cfg, "sorted by density change"))
    return 0


def cmd_predict(args) -> int:
    root, cfg = _setup(args)
    snaps, ledger = _ledger(root, cfg, args)
    if not snaps:
        _err("No data yet. Run `smellwatch collect` first.")
        return 1
    print(report.to_json(ledger=ledger) if args.json else report.render_ledger(ledger, cfg, "sorted by forecast"))
    return 0


def cmd_friction(args) -> int:
    root, cfg = _setup(args)
    base, head = _split_range(root, args.range)
    d = analysis.diff_range(root, cfg, base, head)
    f = score_friction(root, cfg, base, head, d)
    print(report.to_json(friction=f) if args.json else report.render_friction(f))
    return 0


def cmd_comment(args) -> int:
    """Markdown summary of a change, written for a pull-request comment."""
    root, cfg = _setup(args)
    base, head = _split_range(root, args.range)
    d = analysis.diff_range(root, cfg, base, head)
    f = score_friction(root, cfg, base, head, d)
    sys.stdout.write(report.render_markdown(d, f, __version__))
    return 0


def cmd_report(args) -> int:
    root, cfg = _setup(args)
    snaps, ledger = _ledger(root, cfg, args)
    if not snaps:
        _err("No data yet. Run `smellwatch collect` first.")
        return 1
    if args.json:
        print(report.to_json(ledger=ledger))
    else:
        print(report.render_ledger(ledger, cfg))
    return 0


def cmd_track(args) -> int:
    """The whole pipeline: collect -> diff -> trend -> predict -> report."""
    root, cfg = _setup(args)
    with _db(root, cfg) as conn:
        _collect(root, cfg, conn, args)
        snaps = analysis.build_history(conn, cfg)
    ledger = analysis.build_ledger(snaps, cfg)
    base, head = _split_range(root, args.base and f"{args.base}..HEAD" or None)
    d = analysis.diff_range(root, cfg, base, head)
    f = score_friction(root, cfg, base, head, d)
    if args.json:
        print(report.to_json(ledger=ledger, diff=d, friction=f))
        return 0
    print(report.render_ledger(ledger, cfg))
    print()
    print(report.render_diff(d))
    print(report.render_friction(f))
    return 0


HOOK_BEGIN = "# >>> smellwatch >>>"
HOOK_END = "# <<< smellwatch <<<"


def _hook_path(root: Path) -> Path:
    hooks = Path(str(git.run(root, "rev-parse", "--git-path", "hooks")).strip())
    return (hooks if hooks.is_absolute() else root / hooks) / "post-commit"


def _hook_block() -> str:
    py = Path(sys.executable).as_posix()          # forward slashes work in Git's sh on Windows too
    return (f'{HOOK_BEGIN}\n# records this commit in the SmellWatch history (runs in the background)\n'
            f'( "{py}" -m smellwatch collect --repo . >/dev/null 2>&1 & )\n{HOOK_END}\n')


def _strip_block(text: str) -> str:
    if HOOK_BEGIN not in text:
        return text
    pre, _, rest = text.partition(HOOK_BEGIN)
    _, _, post = rest.partition(HOOK_END)
    return (pre.rstrip("\n") + "\n" + post.lstrip("\n")).lstrip("\n") if (pre.strip() or post.strip()) else ""


def cmd_hook(args) -> int:
    root, _cfg = _setup(args)
    path = _hook_path(root)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    clean = _strip_block(existing)
    if args.action == "uninstall":
        if HOOK_BEGIN not in existing:
            print("No SmellWatch hook installed.")
            return 0
        if clean.strip() and clean.strip() != "#!/bin/sh":
            path.write_text(clean)
        else:
            path.unlink()
        print(f"Removed SmellWatch hook from {path}")
        return 0
    body = clean if clean.strip() else "#!/bin/sh\n"
    if not body.endswith("\n"):
        body += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body + _hook_block(), newline="\n")
    try:
        path.chmod(path.stat().st_mode | 0o111)
    except OSError:
        pass
    print(f"Installed post-commit hook: {path}\nEvery commit will now be recorded in the background.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="smellwatch",
                                 description="AI writes fast. Smells accumulate faster. "
                                             "Time-series tracking of code smells.")
    ap.add_argument("--version", action="version", version=f"smellwatch {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def scan_opts(p):
        p.add_argument("--since", help="only history newer than this (e.g. 90d, 12w, 2026-01-01)")
        p.add_argument("--max-commits", type=int, help="keep only the most recent N commits")
        p.add_argument("--every", type=int, default=1, help="sample every Nth commit (speeds up big histories)")
        p.add_argument("--rev", default="HEAD", help="branch/rev to walk (first-parent line)")

    p = sub.add_parser("track", help="run the full pipeline: collect, diff, trend, predict, report")
    _common(p); scan_opts(p)
    p.add_argument("--base", help="base ref for 'this PR' (default: merge-base with main, else HEAD~1)")
    p.set_defaults(fn=cmd_track)

    p = sub.add_parser("collect", help="pull linter output for new commits into the local database")
    _common(p); scan_opts(p); p.set_defaults(fn=cmd_collect)

    p = sub.add_parser("diff", help="net smell increment for a commit or range (BASE..HEAD)")
    _common(p); p.add_argument("range", nargs="?"); p.set_defaults(fn=cmd_diff)

    p = sub.add_parser("trend", help="module smell-density trends")
    _common(p); p.set_defaults(fn=cmd_trend)

    p = sub.add_parser("predict", help="comprehension-decay forecast per module")
    _common(p); p.set_defaults(fn=cmd_predict)

    p = sub.add_parser("friction", help="integration-friction score for a commit or range")
    _common(p); p.add_argument("range", nargs="?"); p.set_defaults(fn=cmd_friction)

    p = sub.add_parser("comment", help="markdown summary of a change, for pull-request comments (used by the GitHub Action)")
    p.add_argument("range", nargs="?"); p.add_argument("--repo", default=".", help="path inside the git repository")
    p.add_argument("--depth", type=int, help="module depth")
    p.set_defaults(fn=cmd_comment)

    p = sub.add_parser("hook", help="install/remove a post-commit hook that records each commit automatically")
    p.add_argument("action", choices=["install", "uninstall"])
    p.add_argument("--repo", default=".", help="path inside the git repository (default: .)")
    p.set_defaults(fn=cmd_hook)

    p = sub.add_parser("report", help="debt ledger from already-collected data")
    _common(p); p.set_defaults(fn=cmd_report)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except git.GitError as e:
        _err(f"smellwatch: {e}")
        return 2
    except LinterError as e:
        _err(f"smellwatch: {e}\nNothing was recorded for this run. Fix the linter setup, or choose another "
             f"with `linters = [...]` in .smellwatch.toml.")
        return 3
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

import json

import pytest

from smellwatch import analysis, git, linters, metrics, store
from smellwatch.cli import main
from smellwatch.config import Config, load_config
from smellwatch.friction import is_test_path, score_friction


# ---------------------------------------------------------------- metrics & linters
def test_python_metrics_separates_code_comments_docstrings():
    src = '"""Module doc."""\n\n# a comment\ndef f(x):\n    """Doc."""\n    if x and x > 1:\n        return 1\n    return 0\n'
    m = metrics.python_metrics(src)
    assert m.comments == 3          # comment + 2 docstring lines
    assert m.loc == 4
    assert m.cx == 2                # if + `and`


def test_builtin_flags_expected_python_smells(tmp_path):
    (tmp_path / "m.py").write_text(
        "import os\n\ndef BadName(a, b, c, d, e, f):\n    try:\n        return 1\n    except:\n        pass\n")
    rules = {i.rule for i in linters.run_builtin(tmp_path, ["m.py"], with_dups=False)}
    assert {"unused-import", "bad-function-name", "too-many-args", "bare-except", "missing-docstring"} <= rules


def test_duplicate_block_detection(tmp_path):
    block = "".join(f"value_{i} = compute({i}) + helper({i})\n" for i in range(8))
    (tmp_path / "a.py").write_text(block)
    (tmp_path / "b.py").write_text(block)
    (tmp_path / "c.py").write_text("x = 1\n")
    issues = linters.run_builtin(tmp_path, ["a.py", "b.py", "c.py"])
    dup = [i for i in issues if i.category == "duplication"]
    assert {i.path for i in dup} == {"a.py", "b.py"}


def test_ruff_category_mapping():
    assert linters.ruff_category("C901") == "complexity"
    assert linters.ruff_category("N802") == "naming"
    assert linters.ruff_category("D103") == "docs"
    assert linters.ruff_category("F401") == "dead_code"
    assert linters.ruff_category("E302") == "style"


# ---------------------------------------------------------------- phase 1: collect + diff
def test_collect_is_incremental(repo, tmp_path):
    from smellwatch import scan
    cfg = load_config(repo)
    conn = store.connect(tmp_path / "db.sqlite")
    first = scan.collect(repo, cfg, conn)
    second = scan.collect(repo, cfg, conn)
    assert first == 21 and second == 0


def test_diff_messy_commit_adds_points_clean_commit_adds_none(repo):
    cfg = load_config(repo)
    head = git.rev_parse(repo, "HEAD")
    messy = analysis.diff_range(repo, cfg, git.rev_parse(repo, "HEAD~4"), git.rev_parse(repo, "HEAD~3"))
    clean = analysis.diff_range(repo, cfg, git.rev_parse(repo, "HEAD~1"), head)
    assert messy.total > 0 and "auth/" in messy.by_module
    assert messy.by_category.get("naming", 0) > 0
    assert clean.total == 0


def test_diff_cli_json(repo, capsys):
    assert main(["diff", "HEAD~4..HEAD~3", "--repo", str(repo), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["diff"]["total"] > 0


# ---------------------------------------------------------------- phase 2: trend + predict
@pytest.fixture(scope="module")
def snaps(repo, tmp_path_factory):
    from smellwatch import scan
    cfg = load_config(repo)
    conn = store.connect(tmp_path_factory.mktemp("db") / "db.sqlite")
    scan.collect(repo, cfg, conn)
    return cfg, analysis.build_history(conn, cfg)


def test_history_replay_tracks_totals(snaps):
    cfg, s = snaps
    totals = [x.total for x in s]
    assert totals[0] == 0 and totals[-1] > 0
    assert totals == sorted(totals)            # fixture only ever adds smells


def test_ledger_ranks_deteriorating_modules_first(snaps):
    cfg, s = snaps
    ledger = analysis.build_ledger(s, cfg)
    names = [e.module for e in ledger]
    assert names[0] == "auth/" and names[-1] == "api/"
    by = {e.module: e for e in ledger}
    assert by["auth/"].risk_slope_per_day > by["api/"].risk_slope_per_day
    assert by["api/"].forecast == "OK" and by["api/"].density == 0


def test_forecast_arithmetic():
    cfg = Config(window_days=30, min_loc=1)
    DAY = analysis.DAY
    mk = lambda i, smells: analysis.Snapshot(  # noqa: E731
        f"s{i}", 1_000_000 + i * 5 * DAY, "x", smells, {},
        {"m/": analysis.ModStats(loc=1000, comments=200, cx=0, smells=smells)}, {"m/": 0})
    # density rises 10 -> 60 smells/KLOC over 25 days: risk must trend up and be forecast to cross
    snaps = [mk(i, 10 + i * 10) for i in range(6)]
    [e] = analysis.build_ledger(snaps, cfg)
    assert e.risk_slope_per_day > 0 and e.status in {"soon", "past", "later"}
    assert analysis.linear_slope([0, 1, 2], [0, 2, 4]) == pytest.approx(2.0)


def test_not_enough_history_is_reported(snaps):
    cfg, s = snaps
    ledger = analysis.build_ledger(s[:2], cfg)
    assert all(e.status == "unknown" for e in ledger)
    assert all(analysis.trend_label(e) == "n/a" for e in ledger)


def test_since_excluding_everything_explains_itself(repo, tmp_path, capsys):
    from smellwatch import scan
    conn = store.connect(tmp_path / "db.sqlite")
    msgs = []
    assert scan.collect(repo, load_config(repo), conn, since="2030-01-01", progress=msgs.append) == 0
    assert any("No commits found in this window" in m for m in msgs)


def test_risk_score_bounds_and_monotonicity():
    w = Config().risk_weights
    lo = analysis.risk_score(0, 0, 0.3, 0, w)
    hi = analysis.risk_score(500, 100, 0.0, 5, w)
    assert 0 <= lo < hi <= 100
    assert analysis.risk_score(10, 10, 0.05, 0.2, w) > analysis.risk_score(10, 10, 0.25, 0.2, w)


# ---------------------------------------------------------------- phase 3: friction
def test_friction_high_for_untested_undocumented_messy_change(repo):
    cfg = load_config(repo)
    base, head = git.rev_parse(repo, "HEAD~4"), git.rev_parse(repo, "HEAD~3")
    d = analysis.diff_range(repo, cfg, base, head)
    f = score_friction(repo, cfg, base, head, d)
    assert f.level == "High" and f.rework_rounds >= 2
    assert {"missing tests", "missing docs"} <= set(f.rework_causes)


def test_friction_low_when_tests_and_docs_present(tmp_path):
    import fixture_repo as fx
    fx.git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "pkg").mkdir(); (tmp_path / "tests").mkdir()
    (tmp_path / "pkg/core.py").write_text('def a():\n    """a."""\n    return 1\n')
    fx.git(tmp_path, "add", "-A"); fx.git(tmp_path, "commit", "-q", "-m", "init", ts=1_700_000_000)
    (tmp_path / "pkg/core.py").write_text(
        'def a():\n    """a."""\n    return 1\n\n\ndef compute_total(x, y):\n    """Sum."""\n    # explained\n'
        '    total = x + y\n    return total\n\n\ndef compute_diff(x, y):\n    """Diff."""\n    # explained\n    return x - y\n')
    (tmp_path / "tests/test_core.py").write_text("from pkg.core import compute_total\n\n\ndef test_it():\n    assert compute_total(1, 2) == 3\n")
    fx.git(tmp_path, "add", "-A"); fx.git(tmp_path, "commit", "-q", "-m", "feat", ts=1_700_100_000)
    cfg = Config(linters=["builtin"])
    base, head = git.rev_parse(tmp_path, "HEAD~1"), git.rev_parse(tmp_path, "HEAD")
    f = score_friction(tmp_path, cfg, base, head, analysis.diff_range(tmp_path, cfg, base, head))
    assert f.level == "Low" and f.rework_rounds == 0


def test_is_test_path():
    assert is_test_path("tests/test_x.py") and is_test_path("src/a.spec.ts") and is_test_path("pkg/x_test.py")
    assert not is_test_path("src/contest.py")


# ---------------------------------------------------------------- CLI end to end
def test_track_end_to_end(repo, capsys):
    assert main(["track", "--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "SmellWatch Report" in out and "auth/" in out and "Integration friction risk" in out


def test_commands_without_data_fail_gracefully(tmp_path, capsys):
    import fixture_repo as fx
    fx.git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.py").write_text("x = 1\n")
    fx.git(tmp_path, "add", "-A"); fx.git(tmp_path, "commit", "-q", "-m", "i")
    assert main(["report", "--repo", str(tmp_path)]) == 1
    assert main(["track", "--repo", str(tmp_path / "does-not-exist")]) == 2


# ---------------------------------------------------------------- post-commit hook
def test_hook_install_runs_on_commit_and_uninstalls(tmp_path):
    import fixture_repo as fx
    fx.git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".smellwatch.toml").write_text('linters = ["builtin"]\n')
    hook = tmp_path / ".git" / "hooks" / "post-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho existing-hook\n")          # pre-existing hook must survive
    assert main(["hook", "install", "--repo", str(tmp_path)]) == 0
    assert main(["hook", "install", "--repo", str(tmp_path)]) == 0   # idempotent
    text = hook.read_text()
    assert "existing-hook" in text and text.count("smellwatch collect") == 1
    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    fx.git(tmp_path, "add", "-A"); fx.git(tmp_path, "commit", "-q", "-m", "c1", ts=1_700_000_000)
    # Execute the installed script directly (git triggers it after every commit; some sandboxes disable hooks).
    import shutil, subprocess, time
    sh = shutil.which("sh")
    if not sh:
        pytest.skip("no POSIX sh available to run the hook script")
    subprocess.run([sh, str(hook)], cwd=tmp_path, check=True)
    db = tmp_path / ".smellwatch" / "smellwatch.db"
    for _ in range(50):                                              # hook runs in the background
        if db.exists() and store.scanned_shas(store.connect(db)):
            break
        time.sleep(0.2)
    assert len(store.scanned_shas(store.connect(db))) == 1
    assert main(["hook", "uninstall", "--repo", str(tmp_path)]) == 0
    assert "smellwatch" not in hook.read_text() and "existing-hook" in hook.read_text()


def test_config_loads_with_bom_and_rejects_bad_toml(tmp_path):
    (tmp_path / ".smellwatch.toml").write_bytes(b'\xef\xbb\xbfmodule_depth = 3\nruff_args = ["--ignore", "D102"]\n[weights]\ndocs = 0.3\n')
    cfg = load_config(tmp_path)
    assert cfg.module_depth == 3 and cfg.ruff_args == ["--ignore", "D102"] and cfg.weight("docs") == 0.3
    (tmp_path / ".smellwatch.toml").write_text("module_depth = = 3")
    with pytest.raises(SystemExit):
        load_config(tmp_path)


# ---------------------------------------------------------------- failure handling
def test_eslint_crash_is_an_error_not_zero_smells(tmp_path, monkeypatch):
    import subprocess
    from smellwatch.linters import LinterError, run_eslint
    (tmp_path / "eslint.config.js").write_text("module.exports = []")
    monkeypatch.setattr(linters.shutil, "which", lambda n: "eslint")
    monkeypatch.setattr(linters.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 2, stdout="", stderr="Oops! Something went wrong! couldn't load config"))
    with pytest.raises(LinterError, match="couldn't load config"):
        run_eslint(tmp_path, ["a.js"])


def test_ruff_unreadable_output_is_an_error(tmp_path, monkeypatch):
    import subprocess
    from smellwatch.linters import LinterError, run_ruff
    monkeypatch.setattr(linters.shutil, "which", lambda n: "ruff")
    monkeypatch.setattr(linters.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 2, stdout="", stderr="error: unknown option"))
    monkeypatch.setattr(linters.json, "loads", lambda s: (_ for _ in ()).throw(json.JSONDecodeError("x", "", 0)))
    with pytest.raises(LinterError):
        run_ruff(tmp_path, ["a.py"], [])


def test_linter_failure_exits_3_and_records_nothing(repo, tmp_path, monkeypatch, capsys):
    from smellwatch.linters import LinterError
    def boom(*a, **k):
        raise LinterError("eslint failed (exit 2): bad config")
    monkeypatch.setattr(linters, "lint", boom)
    import shutil; work = tmp_path / "r"; shutil.copytree(repo, work, ignore=shutil.ignore_patterns(".smellwatch"))
    assert main(["collect", "--repo", str(work)]) == 3
    assert "bad config" in capsys.readouterr().err
    assert not store.scanned_shas(store.connect(work / ".smellwatch" / "smellwatch.db"))


def test_friction_does_not_demand_tests_for_docs_or_config():
    from smellwatch.friction import needs_tests
    assert not needs_tests("docs/conf.py") and not needs_tests("backend/apps/x/apps.py")
    assert not needs_tests("examples/demo.py") and not needs_tests("backend/core/settings/base.py")
    assert needs_tests("src/pkg/core.py") and needs_tests("backend/apps/orders/models.py")


# ---------------------------------------------------------------- pull-request comment
def test_comment_command_for_messy_and_clean_change(repo, capsys):
    assert main(["comment", "HEAD~4..HEAD~3", "--repo", str(repo)]) == 0
    messy = capsys.readouterr().out
    assert messy.startswith("<!-- smellwatch-comment -->")
    assert "adds **+" in messy and "`auth/service.py`" in messy and "Integration friction: High" in messy
    assert "never blocks a merge" in messy
    assert main(["comment", "HEAD~1..HEAD", "--repo", str(repo)]) == 0
    assert "No net change in smell points." in capsys.readouterr().out


def test_comment_markdown_neutralises_hostile_file_names():
    from smellwatch.friction import Friction
    from smellwatch.report import render_markdown
    d = analysis.DiffResult(base="a", head="b", by_category={"docs": 1}, total=1.0,
                            by_file={"evil`|<img src=x onerror=1>@octocat.py": 1.0})
    f = Friction(10.0, "Low", {}, ["missing tests for evil<script>@octocat"], 0)
    md = render_markdown(d, f, "9.9")
    assert "<img" not in md and "<script" not in md and "@octocat" not in md
    assert md.count("`") == 2                      # only the code span we add ourselves


def _fake_gh(tmp_path):
    gh = tmp_path / "gh"
    gh.write_text('#!/usr/bin/env bash\necho "gh $*" >> "$FAKE_LOG"\n'
                  'case "$*" in *"-X PATCH"*|*"-X POST"*) exit 0;; *) [ "$FAKE_EXISTING" = 1 ] && echo 4242; exit 0;; esac\n')
    gh.chmod(0o755)
    return gh


@pytest.mark.skipif(__import__("sys").platform == "win32" or not __import__("shutil").which("bash"),
                    reason="needs bash")
@pytest.mark.parametrize("existing,verb", [("0", "-X POST"), ("1", "-X PATCH")])
def test_post_comment_script_creates_then_updates(tmp_path, existing, verb):
    import os, pathlib, subprocess
    _fake_gh(tmp_path)
    md = tmp_path / "c.md"; md.write_text("<!-- smellwatch-comment -->\nhi\n")
    log = tmp_path / "log"
    script = pathlib.Path(__file__).parent.parent / "scripts" / "post_comment.sh"
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", FAKE_LOG=str(log), FAKE_EXISTING=existing,
               GITHUB_REPOSITORY="me/repo", PR_NUMBER="7")
    p = subprocess.run(["bash", str(script), str(md)], env=env, capture_output=True, text=True)
    assert p.returncode == 0
    calls = log.read_text()
    assert verb in calls and calls.count("-X ") == 1
    assert ("comments/4242" in calls) == (existing == "1")

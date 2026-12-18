"""Thin wrappers around the git CLI."""
from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path
from typing import NamedTuple


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"   # git's well-known empty tree (no /dev/null on Windows)


class GitError(RuntimeError):
    pass


class Commit(NamedTuple):
    sha: str
    ts: int
    author: str
    subject: str


def run(root: Path, *args: str, text: bool = True) -> str | bytes:
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    if p.returncode != 0:
        raise GitError(p.stderr.decode(errors="replace").strip() or f"git {' '.join(args)} failed")
    return p.stdout.decode(errors="replace") if text else p.stdout


def repo_root(path: Path) -> Path:
    try:
        return Path(str(run(path, "rev-parse", "--show-toplevel")).strip())
    except GitError as e:
        raise GitError(f"{path} is not inside a git repository") from e


def rev_parse(root: Path, rev: str) -> str:
    return str(run(root, "rev-parse", "--verify", f"{rev}^{{commit}}")).strip()


def list_commits(root: Path, rev: str = "HEAD", since: str | None = None,
                 max_count: int | None = None) -> list[Commit]:
    """Commits on the first-parent line of `rev`, oldest first."""
    args = ["log", "--first-parent", "--reverse", "--format=%H%x1f%ct%x1f%an%x1f%s", rev]
    if since:
        args.insert(1, f"--since={since}")
    out = str(run(root, *args))
    commits = []
    for line in out.splitlines():
        sha, ts, author, subject = line.split("\x1f", 3)
        commits.append(Commit(sha, int(ts), author, subject))
    if max_count and len(commits) > max_count:
        commits = commits[-max_count:]
    return commits


def commit_info(root: Path, sha: str) -> Commit:
    out = str(run(root, "log", "-1", "--format=%H%x1f%ct%x1f%an%x1f%s", sha)).strip()
    s, ts, a, subj = out.split("\x1f", 3)
    return Commit(s, int(ts), a, subj)


def ls_files(root: Path, sha: str) -> list[str]:
    return [p for p in str(run(root, "ls-tree", "-r", "--name-only", sha)).splitlines() if p]


def changed_files(root: Path, base: str | None, head: str) -> dict[str, str]:
    """path -> status letter (A/M/D). With base=None every file at head counts as added."""
    if base is None:
        return {p: "A" for p in ls_files(root, head)}
    out = str(run(root, "diff", "--name-status", "--no-renames", base, head))
    res = {}
    for line in out.splitlines():
        status, _, path = line.partition("\t")
        res[path] = status[0]
    return res


def numstat(root: Path, base: str | None, head: str) -> dict[str, tuple[int, int]]:
    """path -> (added, deleted) lines between base and head."""
    if base is None:
        base = EMPTY_TREE
    out = str(run(root, "diff", "--numstat", "--no-renames", base, head))
    res = {}
    for line in out.splitlines():
        a, d, path = line.split("\t", 2)
        res[path] = (int(a) if a.isdigit() else 0, int(d) if d.isdigit() else 0)
    return res


def file_at(root: Path, sha: str, path: str) -> str | None:
    try:
        return str(run(root, "show", f"{sha}:{path}"))
    except GitError:
        return None


def merge_base(root: Path, a: str, b: str) -> str | None:
    try:
        return str(run(root, "merge-base", a, b)).strip()
    except GitError:
        return None


def default_base(root: Path, head: str = "HEAD") -> str | None:
    """Best guess at the PR base: merge-base with main/master if on a branch, else HEAD~1."""
    for name in ("origin/main", "origin/master", "main", "master"):
        try:
            run(root, "rev-parse", "--verify", "-q", name)
        except GitError:
            continue
        mb = merge_base(root, name, head)
        if mb and mb != rev_parse(root, head):
            return mb
    try:
        return rev_parse(root, f"{head}~1")
    except GitError:
        return None


def export_tree(root: Path, sha: str, dest: Path, max_bytes: int = 1_000_000) -> None:
    """Materialise the tree at `sha` into `dest` (skipping very large blobs)."""
    data = run(root, "archive", "--format=tar", sha, text=False)
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:  # type: ignore[arg-type]
        members = [m for m in tf.getmembers() if m.isfile() and m.size <= max_bytes]
        try:
            tf.extractall(dest, members=members, filter="data")
        except TypeError:  # Python < 3.12
            tf.extractall(dest, members=members)

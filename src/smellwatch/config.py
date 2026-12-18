"""Configuration, loaded from .smellwatch.toml or [tool.smellwatch] in pyproject.toml."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore

CATEGORIES = ("duplication", "complexity", "naming", "docs", "dead_code",
              "style", "error_prone", "design")

DEFAULT_EXCLUDE = ["node_modules/", "vendor/", "dist/", "build/", ".venv/", "venv/",
                   "migrations/", ".git/", "__pycache__/", ".smellwatch/"]


@dataclass
class Config:
    linters: list[str] = field(default_factory=lambda: ["auto"])
    module_depth: int = 1          # directory depth that defines a "module"; 0 = per file
    window_days: int = 30          # trend/forecast window
    threshold: float = 70.0        # comprehension-risk score at which code is "too risky to touch"
    min_loc: int = 50              # ignore modules smaller than this (density is noise)
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    weights: dict[str, float] = field(default_factory=dict)       # smell-point weight per category
    risk_weights: dict[str, float] = field(default_factory=lambda: {
        "density": 0.35, "complexity": 0.25, "comments": 0.20, "churn": 0.20})
    scales: dict[str, float] = field(default_factory=lambda: {
        "density": 25.0, "complexity": 20.0, "churn": 1.0})   # half-saturation points for the risk score
    ruff_args: list[str] = field(default_factory=list)
    db_path: str = ".smellwatch/smellwatch.db"

    def weight(self, category: str) -> float:
        return float(self.weights.get(category, 1.0))


def load_config(root: Path) -> Config:
    cfg = Config()
    data: dict = {}
    p = root / ".smellwatch.toml"
    if p.exists():
        try:
            data = tomllib.loads(p.read_text(encoding="utf-8-sig"))
        except tomllib.TOMLDecodeError as e:
            raise SystemExit(f"smellwatch: invalid {p.name}: {e}")
    elif (root / "pyproject.toml").exists():
        try:
            data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8-sig")).get("tool", {}).get("smellwatch", {})
        except Exception:
            data = {}
    known = {f.name for f in fields(Config)}
    for k, v in data.items():
        if k in known:
            setattr(cfg, k, v)
    return cfg

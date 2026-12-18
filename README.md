# SmellWatch

> *AI writes fast. Smells accumulate faster.*

SmellWatch is a **time-series tracker for code smells**. It sits on top of the linters you already run
(ruff, pylint, ESLint) and turns their point-in-time output into trend data: how fast is this codebase
rotting, which modules are deteriorating fastest, and when will they become too risky to touch.

It is **not** a linter, **not** a merge gate (no PASS/BLOCK), **not** a fixer, and **not** real-time.

## Install & run

```bash
# from GitHub (replace absoluteace797):
pip install git+https://github.com/absoluteace797/smellwatch
# from PyPI, once a release is published:
pip install smellwatch
# optional linters, the more the better: pip install ruff pylint  /  npm i -g eslint

cd your-repo
smellwatch track            # collect -> diff -> trend -> predict -> report
smellwatch hook install     # then every commit is recorded automatically
```

Requires Python 3.10+ and git. Windows, macOS and Linux are covered by CI.

```
SmellWatch Report â€” last 30 days
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
Module            Smell Density   Trend       Risk  Forecast
auth/             450.8 / KLOC    â†‘ +50%       55   Needs attention in ~4 months
payment/          187.3 / KLOC    â†‘ +50%       44   Needs attention in ~6 months
api/                0.0 / KLOC    â†’ stable      4   OK
â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

This change added: +30 smell points (complexity +6, style +6, duplication +3, naming +3, ...)
Integration friction risk: High (92/100)
  Likely 3 rounds of rework (missing tests + missing docs + style)
```

## Commands

| Command | Capability |
|---|---|
| `smellwatch collect [--since 90d] [--max-commits N] [--every N]` | Pull linter output for new commits into `.smellwatch/smellwatch.db` (incremental: only changed files are re-linted) |
| `smellwatch diff [BASE..HEAD]` | **Smell increment per PR**: net smell points by category, module and file |
| `smellwatch trend` | **Module deterioration**: smell density per module over the window |
| `smellwatch predict` | **Comprehension decay**: forecast of when each module crosses the "no one dares to touch" threshold |
| `smellwatch friction [BASE..HEAD]` | **Integration friction**: style mismatch, missing tests, missing docs |
| `smellwatch report` | **Debt ledger**: modules ranked by urgency |
| `smellwatch track` | The full pipeline in one go |
| `smellwatch hook install` | Post-commit hook: records every commit in the background (`hook uninstall` removes it, keeping any other hook code) |

Every command takes `--json`, `--window DAYS`, `--depth N` (module = first N directories; `0` = per file) and `--repo PATH`.
Add `.smellwatch/` to your `.gitignore`.

## How the numbers work

* **Smell points** = linter findings, bucketed into `duplication, complexity, naming, docs, dead_code, style, error_prone, design`
  and weighted (default 1.0 each).
* **Smell density** = weighted smell points per KLOC of code (blank lines and comments excluded).
* **Comprehension-risk score (0-100)** per module per commit = weighted blend of smell density (35%),
  complexity density (25%), comment-coverage gap (20%) and 30-day churn rate (20%). Each input is squashed
  into 0..1, so the score is bounded and comparable across modules.
* **Forecast** = linear fit of the risk score over the window; days until it reaches `threshold` (default 70).
  Needs >= 3 snapshots spanning >= 5 days, otherwise "Not enough history".
* **Friction** = 40% missing tests + 30% missing docs + 30% style mismatch. Missing tests = changed source files
  without a matching touched test file (weighted by lines added); missing docs = new public functions/classes
  without a docstring/doc comment; style = new naming/style smells per 100 added lines.

All weights and scales are heuristics, so tune them in `.smellwatch.toml` and treat the output as
"where to look", not as ground truth.

## Configuration (`.smellwatch.toml` or `[tool.smellwatch]` in pyproject.toml)

```toml
linters = ["ruff", "eslint"]   # default "auto": ruff|pylint for Python, eslint for JS/TS, else builtin
module_depth = 2               # auth/api/ instead of auth/
window_days = 30
threshold = 70
min_loc = 50                   # ignore tiny modules
exclude = ["node_modules/", "vendor/", "generated/"]

[weights]                      # per-category smell-point weight
duplication = 2.0
docs = 0.5

[scales]                       # density at which the density component of risk reaches 50%
density = 25.0
```

## Linters

| Adapter | Notes |
|---|---|
| `ruff` | Run with `--isolated` and a fixed rule set, so history is comparable even if your config changes |
| `pylint` | Uses message IDs to categorise (R0801 -> duplication, R09xx -> complexity, ...). Much slower than ruff on big repos |
| `eslint` | Runs only if the repo has an ESLint config; uses *your* rules and your installed `node_modules` (shared configs/plugins). Legacy `.eslintrc` projects are supported |
| `builtin` | Zero-dependency fallback (docstrings, naming, complexity, dead imports, duplicate blocks). Exists so the tool works out of the box and for tests |
| *SonarQube* | **Not implemented.** Sonar only exposes current state over its API, so per-commit history needs CI integration (see below) |

Cross-file duplication is always checked with the built-in 6-line-window detector for files that changed.

## If a linter fails

SmellWatch stops with exit code 3 and records nothing, instead of treating a crashed linter as "zero smells"
(which would poison the history). Fix the linter setup, or choose another with `linters = [...]`.

## Known limits / next steps

* Incremental collection re-lints only changed files, so a smell that appears in an *unchanged* file because
  of a change elsewhere (e.g. pylint R0801 against a new copy) is attributed when that file next changes.
  Use `--every N` for coarse sampling on large histories; scanning cost is one `git archive` per commit.
* History walks the first-parent line, so squash/merge commits are the "PRs".
* SonarQube: add an adapter that ingests the scanner's report in CI at each merge and writes rows via `store.save_commit`.
* Friction heuristics are intentionally simple; calibrate them against your own revision history.

## Development

```bash
pip install -e '.[dev]' && pytest
```

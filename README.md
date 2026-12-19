# SmellWatch

[![CI](https://github.com/absoluteace797/smellwatch/actions/workflows/ci.yml/badge.svg)](https://github.com/absoluteace797/smellwatch/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/smellwatch)](https://pypi.org/project/smellwatch/)
[![Python](https://img.shields.io/pypi/pyversions/smellwatch)](https://pypi.org/project/smellwatch/)
[![License: MIT](https://img.shields.io/pypi/l/smellwatch)](https://github.com/absoluteace797/smellwatch/blob/main/LICENSE)

> *AI writes fast. Smells accumulate faster.*

**SmellWatch tracks code smells over time.** A linter tells you what is wrong *today*. SmellWatch records
every commit and tells you which modules are getting worse, how fast, and roughly when they will become
too risky to touch.

It sits on top of the linters you already run (ruff, pylint, ESLint). It is **not** a linter, **not** a
merge gate (nothing is ever blocked), **not** a fixer, and **not** real-time.

> **Status: alpha (0.1.x).** It works and is tested, but the scoring weights are heuristics that have not
> yet been validated against real incident data. See [Limitations](#limitations).

## Try it in 60 seconds

```bash
pip install smellwatch
pip install ruff            # recommended linter for Python; for JS/TS install eslint instead

cd your-git-repo
smellwatch track            # scan history, then report
smellwatch hook install     # optional: record every future commit automatically
```

Requires Python 3.10+ and git. Tested on Linux, macOS and Windows.

## What you get

| Command | Answers |
|---|---|
| `smellwatch diff BASE..HEAD` | How many smell points did this change add, and where? |
| `smellwatch trend` | Which modules are getting smellier over the last N days? |
| `smellwatch predict` | When will each module cross the "no one dares to touch it" threshold? |
| `smellwatch friction BASE..HEAD` | Will this change need rework: missing tests, missing docs, style mismatch? |
| `smellwatch report` | One ranked list of modules by urgency |
| `smellwatch comment BASE..HEAD` | The same diff and friction as a markdown pull-request comment |
| `smellwatch track` | All of the above in one go |
| `smellwatch collect` / `hook install` | Record history manually / automatically after each commit |

Every command accepts `--json`, `--window DAYS`, `--depth N` (how many directory levels make a "module") and `--repo PATH`.

### Example output

From the synthetic 10-week repository that the test suite builds (one module rots quickly, one slowly,
one stays clean). This is demo data, not a real project:

```
SmellWatch Report — last 30 days
──────────────────────────────────────────────────────────────────────────────
Module            Smell Density   Trend       Risk  Forecast
auth/             450.8 / KLOC    ↑ +50%       55   Needs attention in ~4 months
payment/          187.3 / KLOC    ↑ +50%       44   Needs attention in ~6 months
api/                0.0 / KLOC    → stable      4   OK
──────────────────────────────────────────────────────────────────────────────

This change added: +30 smell points (complexity +6, style +6, duplication +3, naming +3, ...)
Integration friction risk: High (92/100)
  Likely 3 rounds of rework (missing tests + missing docs + style)
```

## Use it on pull requests (GitHub Action)

Add `.github/workflows/smellwatch.yml` to your repository:

```yaml
name: SmellWatch
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  smells:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: absoluteace797/smellwatch@v0.1.2
```

Every pull request gets one comment, updated on each push, with the smell points the change adds, the files
behind them, and the integration-friction estimate. It is informational only and never fails the check.

| Input | Default | Meaning |
|---|---|---|
| `packages` | `ruff` | Extra pip packages (linters) to install. Use `pylint` or add your own. |
| `version` | latest | Pin a smellwatch version. |
| `python-version` | `3.12` | Python used to run it. |
| `working-directory` | `.` | For monorepos. |
| `comment` | `true` | Set `false` to write only the job summary. |
| `base-ref` | PR base | Branch to compare against. |

JavaScript or TypeScript projects: set up Node and install your dependencies (so ESLint and its plugins exist)
in an earlier step. Pull requests from forks cannot receive comments (GitHub gives them a read-only token); the
report appears in the job summary instead. The comment covers the change itself; trends need recorded history,
which a fresh CI runner does not have.

## How it works

```
 git history ──► for each new commit:                     ┌──────────────────────┐
                 export tree ─► run linters on the files  │ SQLite time series   │
                 that changed ─► measure LOC/comments/    │ (per commit, per     │
                 complexity ─────────────────────────────►│  changed file)       │
                                                          └──────────┬───────────┘
                                                                     │ replay deltas
                          ┌──────────────────┬───────────────────────┼───────────────┐
                          ▼                  ▼                       ▼               ▼
                        diff               trend                  predict         friction
                  (PR increment)     (density per module)   (risk score + linear    (tests/docs/
                                                             fit -> forecast)        style signals)
```

* **Smell points**: linter findings bucketed into `duplication, complexity, naming, docs, dead_code, style, error_prone, design`, each with a configurable weight.
* **Smell density**: weighted smell points per 1,000 lines of code.
* **Comprehension-risk score (0-100)** per module per commit: a blend of smell density (35%), complexity density (25%), comment-coverage gap (20%) and 30-day churn (20%). Each input is squashed into 0..1 so the score is bounded and comparable across modules.
* **Forecast**: a linear fit of the risk score over the window, extrapolated to the threshold (default 70). With fewer than 3 data points over 5 days it says "Not enough history" instead of guessing.
* **Friction**: 40% missing tests + 30% missing docs + 30% style mismatch, from simple, documented heuristics.

## Design decisions

* **Aggregate, don't reinvent.** Detection comes from tools teams already trust and configure. A small zero-dependency `builtin` checker exists only so the tool works out of the box and tests are deterministic.
* **Cheap history.** Only files changed by a commit are re-linted and stored; each snapshot is rebuilt by replaying those deltas. Scanning a long history costs roughly one `git archive` per commit.
* **Fail loudly.** If a linter crashes, SmellWatch stops (exit code 3) and records nothing. This rule came from a real bug: on the Express repository, an incompatible ESLint setup crashed and the first version quietly reported "0 smells", which would have poisoned the history with false zeros.
* **Comparable history.** ruff runs with a fixed rule set (`--isolated`), so a change to your own lint config does not create a fake trend. If you change the rules, delete `.smellwatch/` and rescan.
* **Honest uncertainty.** Heuristic numbers are labelled as such and configurable; trends show `n/a` rather than "stable" when there is not enough data to tell.
* **Cross-platform from the start.** Things that only break on someone else's machine were fixed by testing there: no `/dev/null` on Windows, explicit UTF-8 everywhere, tolerance for a byte-order mark in config files.

## Quality

* 28 automated tests, including an end-to-end test against a synthetic git history with known smell growth, and tests that linter failures are loud.
* CI runs the suite on Ubuntu, Windows and macOS with Python 3.10, 3.12 and 3.13, and checks the package builds.
* Releases are published by GitHub Actions through PyPI Trusted Publishing, so every file on PyPI carries verifiable provenance back to the commit it was built from.
* Exercised on real open-source repositories (requests, click, express) with the ruff, pylint and ESLint adapters.
* No runtime dependencies on Python 3.11+ (one small one, `tomli`, on 3.10).

## Configuration

`.smellwatch.toml` in the repository root (or `[tool.smellwatch]` in `pyproject.toml`):

```toml
linters = ["ruff", "eslint"]   # default "auto": ruff or pylint for Python, eslint for JS/TS, else builtin
module_depth = 2               # "apps/orders/" instead of "apps/"
window_days = 30
threshold = 70
min_loc = 50                   # ignore tiny modules
exclude = ["node_modules/", "vendor/", "generated/"]
ruff_args = ["--ignore", "D102"]   # e.g. stop counting missing method docstrings

[weights]                      # smell-point weight per category
duplication = 2.0
docs = 0.3

[scales]                       # density at which the density part of the risk score reaches 50%
density = 25.0
```

## Linters

| Adapter | Notes |
|---|---|
| `ruff` | Fixed rule set, fast. The recommended choice for Python. |
| `pylint` | Categorised by message ID. Much slower than ruff on large repositories. |
| `eslint` | Runs only if the repo has an ESLint config; uses your rules and your installed `node_modules`. Legacy `.eslintrc` supported. |
| `builtin` | Zero-dependency fallback: docstrings, naming, complexity, unused imports, duplicate blocks. |

SonarQube is not supported: its API exposes only the current state, so per-commit history would need a CI integration.

## Limitations

* **The scoring is unvalidated.** The risk weights, the 70-point threshold and the friction heuristics are reasoned guesses. They rank test data sensibly, but nobody has yet checked whether the forecasts predict real maintenance trouble. Treat the output as "where to look", and tune the weights to your codebase.
* Only changed files are re-linted per commit, so a smell that appears in an *unchanged* file because of a change elsewhere (for example cross-file duplication) is attributed when that file next changes.
* History follows the first-parent line, so merge and squash commits act as the "pull requests".
* The "missing tests" signal matches changed source files to changed test files by name, which is crude.
* Tested on a limited number of repositories. Bug reports with the failing output are very welcome.

## Roadmap

* Validate and calibrate the scoring against real project histories.
* `smellwatch diff --rules` to show the top individual rules behind a change.
* An ingestion adapter for SonarQube reports.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## License

MIT

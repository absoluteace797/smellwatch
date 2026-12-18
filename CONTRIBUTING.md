# Contributing

Bug reports and pull requests are welcome. For a bug, please include the command you ran, the full output,
and your OS and Python version.

## Setup

```bash
git clone https://github.com/absoluteace797/smellwatch
cd smellwatch
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1      macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
```

The tests build a throwaway git repository with a known smell history (`tests/fixture_repo.py`), so they need
only `git` on your PATH.

## Adding a linter adapter

1. In `src/smellwatch/linters.py`, write `run_<name>(root, files) -> list[Issue]` and a function mapping the
   linter's rule IDs to a category from `config.CATEGORIES`.
2. If the linter's output cannot be parsed or it crashes, raise `LinterError`. Never return an empty list for a
   failure, because that records false "zero smell" data.
3. Register it in `lint()` and `available_linters()`, add a test, and mention it in the README.

## Pull requests

* Keep the test suite green, and add a test for new behaviour.
* Heuristics (weights, thresholds) need a short note on why the new value is better.
* Do not edit files with PowerShell `Set-Content -Encoding utf8` on Windows PowerShell 5.1: it re-encodes
  text and adds a byte-order mark. Use your editor.

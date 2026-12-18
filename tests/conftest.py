import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import fixture_repo  # noqa: E402


@pytest.fixture(scope="session")
def repo(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("repo")
    fixture_repo.build(root)
    # deterministic, dependency-free measurement for tests
    (root / ".smellwatch.toml").write_text('linters = ["builtin"]\n')
    return root

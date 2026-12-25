# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""The linters over the whole repository, with the rules that pyproject.toml sets.

As tests they run wherever the tests do, CI included, at the versions that uv.lock pins.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest

from machine import ROOT, command

if TYPE_CHECKING:
    from pathlib import Path

FOLDERS = ("bin", "tools", "tests/standins", "tests/guards")
SCRIPTS = tuple(path for folder in FOLDERS for path in sorted((ROOT / folder).iterdir()))
LINTERS: dict[str, tuple[str | Path, ...]] = {
    "shellcheck": ("shellcheck", *SCRIPTS),
    "shfmt": ("shfmt", "--diff", *SCRIPTS),
    "ruff check": ("ruff", "check"),
    "ruff format": ("ruff", "format", "--check"),
    "mypy": ("mypy",),
    "rumdl": ("rumdl", "check", "--deny-config-warnings"),
    "actionlint": ("actionlint",),  # it runs ShellCheck too, on the workflow's own scripts
    "zizmor": ("zizmor", "--offline", "--quiet", "--persona=auditor", ".github"),
}


@pytest.mark.parametrize("linter", LINTERS)
def test_linter_reports_nothing(linter: str) -> None:
    """A missing linter fails rather than skips: a run must not pass by not looking.

    What it writes to stderr fails too, since that is where a mistake in its settings shows.
    """
    argv = LINTERS[linter]
    assert shutil.which(argv[0]), f"{argv[0]} is missing: run the tests with uv run"
    result = command(*argv, cwd=ROOT, timeout=120)
    assert (result.returncode, result.stderr) == (0, ""), result.stdout

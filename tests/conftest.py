# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""The fixtures every test can ask for: a fake web server, and a made-up machine."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from machine import FakeWeb, Machine

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def web() -> Iterator[FakeWeb]:
    """Serve the fake web for the length of one test."""
    fake = FakeWeb()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def machine(tmp_path: Path, web: FakeWeb) -> Iterator[Machine]:
    """Make a machine, and fail if a script did there what no test has foreseen.

    The scripts carry on after some failures, so a refused call need not show in their status.
    """
    made = Machine(tmp_path, web)
    yield made
    unforeseen = made.lines("refused") + web.unknown
    if unforeseen:
        pytest.fail(f"no answer was foreseen for: {unforeseen}")

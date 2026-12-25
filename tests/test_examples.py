# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""The container file that the README has people copy: it has to work as it is."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from machine import EXAMPLES, IMAGE

if TYPE_CHECKING:
    from machine import Machine

CONTAINER = (EXAMPLES / "otel-lgtm.container").read_text()


def test_updater_works_with_the_container_file(machine: Machine) -> None:
    """It finds all that it needs there, and keeps each setting; only the ports are the test's."""
    file = re.sub(r"127\.0\.0\.1:\d+:", f"{machine.web.address}:", CONTAINER)
    file = re.sub(f"{IMAGE}:.*", f"{IMAGE}:0.43.0", file)
    machine.quadlet.write_text(file)
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    for program in ("Prometheus", "Loki", "Tempo"):
        assert f"{program.upper()}_EXTRA_ARGS: still passed to {program}" in result.stdout
        assert f"its {program} accepts it" in result.stdout
    assert "kept so far: metrics for 1y, logs for good, traces for 8760h" in result.stdout
    assert machine.quadlet.read_text() == file.replace("0.43.0", "0.44.0")


def test_ports_are_for_this_machine_only() -> None:
    """Whoever reaches Grafana is its admin, and reads and changes whatever is there."""
    ports = re.findall(r"^PublishPort=(.*)$", CONTAINER, re.MULTILINE)
    assert ports == [f"127.0.0.1:{port}:{port}" for port in (3000, 4317, 4318)]

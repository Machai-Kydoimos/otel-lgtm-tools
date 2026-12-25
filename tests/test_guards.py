# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""The guards of the rehearsal, before it is trusted beside a live stack.

Behind them are no real programs here, only ones that say what would have reached them.
"""

from __future__ import annotations

import os
import shlex
from typing import TYPE_CHECKING

import pytest

from machine import IMAGE, ROOT, command

if TYPE_CHECKING:
    from pathlib import Path

    from machine import Result

GUARDS = ROOT / "tests" / "guards"
IMAGES = f"""\
{IMAGE}:0.42.0
{IMAGE}:0.43.0
{IMAGE}:0.44.0
{IMAGE}:0.44.01
localhost/otel-lgtm:rollback-v0.43.0
localhost/test:rollback-v0.43.0
localhost/test-of-another:rollback-v0.43.0
"""


def guarded(call: str, folder: Path) -> Result:
    """Run a command through the guards of a stack called `test`."""
    behind = folder / "behind"
    behind.mkdir()
    for name in ("podman", "systemctl", "curl"):
        program = behind / name
        program.write_text(f'#!/bin/sh\necho "reached: {name} $*"\n')
        if name == "podman":
            text = f"#!/bin/sh\n[ \"$1\" != images ] || cat <<'EOF'\n{IMAGES}EOF\n"
            program.write_text(f'{text}echo "reached: {name} $*, in $HOME"\n')
        program.chmod(0o755)
    env = {
        "PATH": f"{GUARDS}:{behind}:{os.environ['PATH']}",
        "HOME": "/nowhere",
        "GUARD_HOME": "/somewhere",
        "GUARD_REFUSED": str(folder / "refused"),
        "GUARD_STACK": "test",
        "GUARD_IMAGE": IMAGE,
        "GUARD_RELEASES": "0.43.0 0.44.0",
        "GUARD_GRAFANA": "127.0.0.1:13000",
        "GUARD_OTLP": "127.0.0.1:14318",
        "OTEL_LGTM_QUADLET": str(folder / "none"),
    }
    argv = shlex.split(call)
    return command(GUARDS / argv[0], *argv[1:], env=env)


@pytest.mark.parametrize(
    "call",
    [
        # What belongs to a live stack, as the updater would name it
        "podman exec otel-lgtm env",
        "podman volume inspect lgtm-data --format x",
        "podman unshare tar -C /x/volumes/lgtm-data/_data -czf backup grafana",
        "podman unshare sh -c \"cd '/x/volumes/lgtm-data/_data' && mv grafana aside\"",
        "podman unshare mv /x/volumes/test-data/_data/grafana /x/volumes/lgtm-data/_data/grafana",
        f"podman tag {IMAGE}:0.43.0 localhost/otel-lgtm:rollback-v0.43.0",
        f"podman tag localhost/test:rollback-v0.43.0 {IMAGE}:0.43.0",
        f"podman rmi {IMAGE}:0.43.0",
        "podman rmi localhost/otel-lgtm:rollback-v0.43.0",
        "podman rmi localhost/test-of-another:rollback-v0.43.0",
        "systemctl --user restart otel-lgtm.service",
        "systemctl --user stop otel-lgtm.service",
        "systemctl --user start otel-lgtm-update-check.service",
        "curl -fsS http://127.0.0.1:3000/api/health",
        "curl -s http://127.0.0.1:4318/v1/logs",
        "curl -s http://127.0.0.1:13000.example.com/",
        "curl -fsS https://hub.docker.com/v2/",
        # What the updater never does
        "podman unshare rm -rf /x/images",
        "podman run -d image",
        "podman run --rm -v lgtm-data:/data image",
        "podman run --rm --volume=lgtm-data:/data image",
        "podman run --rm --mount type=volume,src=lgtm-data,dst=/data image",
        "podman image rm test",
        "podman volume rm test-data",
        "podman system prune",
        "systemctl --user daemon-reexec",
        "systemctl --user stop test.service otel-lgtm.service",
    ],
)
def test_refused(tmp_path: Path, call: str) -> None:
    """Nothing reaches the program behind the guard, and the call is noted down."""
    result = guarded(call, tmp_path)
    assert (result.returncode, result.stdout) == (97, "")
    assert (tmp_path / "refused").read_text() == " ".join(shlex.split(call)) + "\n"


@pytest.mark.parametrize(
    "call",
    [
        "podman exec test env",
        "podman volume inspect test-data --format x",
        "podman unshare tar -C /x/volumes/test-data/_data -czf backup grafana",
        "podman unshare cp /tmp/backup.db /x/volumes/test-data/_data/rolling-back/grafana.db",
        f"podman image exists {IMAGE}:0.43.0",
        f"podman run --rm --network none --entrypoint tempo {IMAGE}:0.44.0 -flag=1 -version",
        f"podman tag {IMAGE}:0.43.0 localhost/test:rollback-v0.43.0",
        "podman rmi localhost/test:rollback-v0.42.0",
        "systemctl --user daemon-reload",
        "systemctl --user restart test.service",
        "curl -fsS http://127.0.0.1:13000/api/health",
        "curl -m 10 -s http://127.0.0.1:14318/v1/logs",
    ],
)
def test_let_through(tmp_path: Path, call: str) -> None:
    """What the updater does to the throwaway stack reaches the program as it is."""
    result = guarded(call, tmp_path)
    home = ", in /somewhere" if call.startswith("podman") else ""
    assert (result.returncode, result.stdout) == (0, f"reached: {call}{home}\n")
    assert not (tmp_path / "refused").exists()


def test_images_of_others_are_hidden(tmp_path: Path) -> None:
    """Pruning cannot remove what it does not see."""
    result = guarded("podman images --format x", tmp_path)
    assert result.stdout.split() == [
        f"{IMAGE}:0.43.0",
        f"{IMAGE}:0.44.0",
        "localhost/test:rollback-v0.43.0",
    ]


def test_nothing_is_pulled(tmp_path: Path) -> None:
    """Upstream may have replaced a release since, and a live stack may use the one that is here."""
    result = guarded(f"podman pull -q {IMAGE}:0.44.0", tmp_path)
    assert (result.returncode, result.stdout) == (0, "")

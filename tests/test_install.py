# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""Run tools/install.sh from a clone made for the test, into the made-up machine's home."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest

from machine import EXAMPLES, ROOT

if TYPE_CHECKING:
    from pathlib import Path

    from machine import Machine, Result

SCRIPTS = [path.name for path in sorted((ROOT / "bin").iterdir())]
OLD = "#!/bin/sh\necho old\n"


class Clone:
    """A clone of this repository, as far as the installer is concerned, with one commit."""

    def __init__(self, machine: Machine, folder: Path) -> None:
        """Copy the scripts as they are now, and commit them."""
        self.machine = machine
        self.folder = folder
        self.installed = machine.home / ".local/bin"
        for part in ("bin", "tools"):
            shutil.copytree(ROOT / part, folder / part)
        self.git("init", "--quiet")
        self.git("add", ".")
        self.git("-c", "user.name=a", "-c", "user.email=a", "commit", "--quiet", "--message=one")
        self.commit = self.git("rev-parse", "--short", "HEAD").stdout.strip()

    def git(self, *args: str) -> Result:
        """Run git in this clone."""
        result = self.machine.run("git", "-C", self.folder, *args)
        assert result.returncode == 0, result.stderr
        return result

    def install(self, *args: str, **env: str) -> Result:
        """Run the installer."""
        return self.machine.run(self.folder / "tools/install.sh", *args, **env)

    def old_copy(self) -> Path:
        """Have an older copy of the first script installed, and return its path."""
        self.installed.mkdir(parents=True)
        path = self.installed / SCRIPTS[0]
        path.write_text(OLD)
        path.chmod(0o755)
        return path


@pytest.fixture
def clone(machine: Machine, tmp_path: Path) -> Clone:
    """Make a clone to install from."""
    return Clone(machine, tmp_path / "clone")


def test_first_install(clone: Clone) -> None:
    """It makes the folder, names the commit, and says what is still missing."""
    result = clone.install()
    assert result.returncode == 0, result.stderr
    for name in SCRIPTS:
        assert (clone.installed / name).read_bytes() == (ROOT / "bin" / name).read_bytes()
        assert oct((clone.installed / name).stat().st_mode) == "0o100755"
        assert f"{name}: installed {clone.commit} of 20" in result.stdout
    assert sorted(path.name for path in clone.installed.iterdir()) == SCRIPTS
    assert "is not on PATH" in result.stderr
    assert "no otel-lgtm-update-check.timer is enabled" in result.stderr


def test_nothing_missing(clone: Clone) -> None:
    """With the timer enabled and the folder on PATH there is nothing to say."""
    (clone.machine.fake / "units/otel-lgtm-update-check.timer").touch()
    result = clone.install(PATH=f"{clone.machine.env['PATH']}:{clone.installed}")
    assert (result.returncode, result.stderr) == (0, "")


def test_replaced_copies_are_kept(clone: Clone) -> None:
    """Each under a name of its own, also on the same day, and not as one more command."""
    path = clone.old_copy()
    for _ in range(2):
        path.write_text(OLD)
        result = clone.install()
        assert result.returncode == 0, result.stderr
    kept = sorted(clone.installed.glob(f"{SCRIPTS[0]}.bak-*"))
    assert [(old.read_text(), old.stat().st_mode & 0o111) for old in kept] == [(OLD, 0)] * 2
    assert path.read_bytes() == (ROOT / "bin" / SCRIPTS[0]).read_bytes()


def test_run_under_way_keeps_its_file(clone: Clone) -> None:
    """Bash reads a script while it runs it, so the old file must stay as it is."""
    with clone.old_copy().open() as running:
        assert clone.install().returncode == 0
        assert running.read() == OLD


def test_second_install_changes_nothing(clone: Clone) -> None:
    """What is installed already is not replaced, so no copies of the same pile up."""
    clone.install()
    before = clone.machine.files()
    result = clone.install()
    assert result.stdout.splitlines() == [f"{name}: already installed" for name in SCRIPTS]
    assert clone.machine.files() == before


@pytest.mark.parametrize("first", [True, False])
def test_dry_run_installs_nothing(clone: Clone, first: bool) -> None:  # noqa: FBT001
    """With -n it says what it would do, and shows the changes to what is installed."""
    if not first:
        clone.old_copy()
    before = clone.machine.files()
    result = clone.install("-n")
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("would install") == len(SCRIPTS)
    assert ("would create" in result.stdout, "\n-echo old\n" in result.stdout) == (first, not first)
    assert clone.machine.files() == before
    assert clone.installed.exists() != first


def test_uncommitted_changes(clone: Clone) -> None:
    """What is installed has to be traceable to a commit, unless -f insists."""
    with (clone.folder / "bin" / SCRIPTS[0]).open("a") as script:
        script.write("# a change\n")
    result = clone.install()
    assert (result.returncode, clone.installed.exists()) == (1, False)
    assert f" M bin/{SCRIPTS[0]}" in result.stderr
    result = clone.install("-f")
    assert result.returncode == 0, result.stderr
    assert f"{SCRIPTS[0]}: installed {clone.commit} of " in result.stdout
    assert "+ uncommitted changes" in result.stdout


def test_download_has_no_commit(clone: Clone) -> None:
    """GitHub's archives hold every file but .git."""
    (clone.folder / ".git").rename(clone.folder / "no longer .git")
    result = clone.install()
    assert result.returncode == 0, result.stderr
    assert f"{SCRIPTS[0]}: installed from a download" in result.stdout


def test_broken_script(clone: Clone) -> None:
    """One script that bash cannot read keeps all of them from being installed."""
    (clone.folder / "bin" / SCRIPTS[-1]).write_text("if then\n")
    result = clone.install("-f")
    assert result.returncode != 0
    assert "syntax error" in result.stderr
    assert not clone.installed.exists()


@pytest.mark.parametrize("args", [["-x"], ["now"]])
def test_wrong_usage(clone: Clone, args: list[str]) -> None:
    """A mistyped option must not install anything."""
    result = clone.install(*args)
    assert (result.returncode, clone.installed.exists()) == (2, False)
    assert "usage: tools/install.sh [-n] [-f]" in result.stderr


def test_example_units_run_what_is_installed(clone: Clone, tmp_path: Path) -> None:
    """The real systemd takes them, and finds the script where the installer has put it."""
    units = sorted(EXAMPLES.glob("otel-lgtm-update-check.*"))
    argv = ("systemd-analyze", "--user", "verify")
    runtime = {"XDG_RUNTIME_DIR": str(tmp_path)}
    before = clone.machine.run(*argv, *units, **runtime)
    assert "otel-lgtm-update-check is not executable: No such file" in before.stderr
    assert clone.install().returncode == 0
    after = clone.machine.run(*argv, *units, **runtime)
    assert (after.returncode, after.stdout, after.stderr) == (0, "", "")

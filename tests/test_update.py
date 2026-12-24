# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""otel-lgtm-update on a made-up machine: what it changes, what it checks and what it refuses."""

from __future__ import annotations

import re
import sqlite3
import tarfile
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from machine import IMAGE, PROXY, RETENTION, ROOT, TEMPO_CONFIG, command

if TYPE_CHECKING:
    from pathlib import Path

    from machine import Machine

YEAR = f"Environment=TEMPO_EXTRA_ARGS={RETENTION}=8760h"
FEATURE = "--enable-feature=created-timestamp-zero-ingestion"
STAMP = r"\d{4}-\d\d-\d\d-\d{6}"


def dashboards(database: Path) -> list[str]:
    """Return the titles in one of the made-up Grafana databases."""
    with closing(sqlite3.connect(database)) as db:
        return [title for (title,) in db.execute("select title from dashboard")]


# ── A whole update ────────────────────────────────────────────────────────────


def test_update_runs_the_new_release(machine: Machine) -> None:
    """It pulls first, restarts once, and changes one line of the container file."""
    before = machine.quadlet.read_text()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Done: otel-lgtm 0.44.0 is running." in result.stdout
    assert machine.running() == "0.44.0"
    assert machine.quadlet.read_text() == before.replace("0.43.0", "0.44.0")
    calls = machine.lines("calls")
    assert calls.count("systemctl --user restart otel-lgtm.service") == 1
    pull = calls.index(f"podman pull -q {IMAGE}:0.44.0")
    assert pull < calls.index("systemctl --user restart otel-lgtm.service")


def test_update_keeps_a_way_back(machine: Machine) -> None:
    """The backup leaves out what a rollback can do without, and has a sound database."""
    before = machine.quadlet.read_text()
    assert machine.update("--yes", "0.44.0").returncode == 0
    (archive,) = machine.backups.glob("*.tar.gz")
    (database,) = machine.backups.glob("*.grafana.db")
    (copy,) = machine.quadlet.parent.glob("*.bak-*")
    stamps = {re.findall(STAMP, path.name)[0] for path in (archive, database, copy)}
    assert len(stamps) == 1, "the three belong together, so they share a stamp"
    with tarfile.open(archive) as tar:
        names = {name for name in tar.getnames() if name.count("/") == 1}
    assert names == {"grafana/data", "prometheus/wal", "loki/chunks", "tempo/blocks"}
    assert dashboards(database) == ["of 0.43.0"]
    assert copy.read_text() == before
    assert "localhost/otel-lgtm:rollback-v0.43.0" in machine.images


def test_printed_rollback_works(machine: Machine) -> None:
    """The commands it prints bring back the old release, with Grafana's data of before."""
    before = machine.quadlet.read_text()
    printed = machine.update("--yes", "0.44.0").stdout
    data = machine.fake / "volumes/lgtm-data"
    with closing(sqlite3.connect(data / "grafana/data/grafana.db")) as db, db:
        db.execute("update dashboard set title = 'migrated by 0.44.0'")
    commands = re.findall(r"^  (.*)$", printed.split("To roll back")[1], re.MULTILINE)[:4]
    result = machine.run("bash", "-ec", "\n".join(commands))
    assert result.returncode == 0, result.stderr
    assert machine.running() == "0.43.0"
    assert machine.quadlet.read_text() == before
    assert dashboards(data / "grafana/data/grafana.db") == ["of 0.43.0"]
    (aside,) = data.glob("grafana.rolled-back-*")
    assert dashboards(aside / "data/grafana.db") == ["migrated by 0.44.0"]


def test_update_prunes_what_no_rollback_needs(machine: Machine) -> None:
    """The two newest releases, the newest three backups and any copy made by hand stay."""
    for release in ("0.41.2", "0.42.0"):
        machine.add_image(f"{IMAGE}:{release}", release)
        machine.add_image(f"localhost/otel-lgtm:rollback-v{release}", release)
    machine.add_image("docker.io/library/debian:12", "12")
    machine.backups.mkdir(parents=True)
    stamps = [f"2026-11-{day}-090000" for day in ("06", "13", "20", "27")]
    for stamp in stamps:
        for ending in ("tar.gz", "grafana.db"):
            (machine.backups / f"lgtm-data-v0.42.0-{stamp}.{ending}").touch()
    for ending in (*stamps, "2026-09-23"):
        machine.quadlet.with_name(f"otel-lgtm.container.bak-{ending}").touch()
    assert machine.update("--yes", "0.44.0").returncode == 0
    assert machine.images == {
        f"{IMAGE}:0.43.0",
        f"{IMAGE}:0.44.0",
        "localhost/otel-lgtm:rollback-v0.43.0",
        "docker.io/library/debian:12",
    }
    kept = {re.findall(STAMP, path.name)[0] for path in machine.backups.iterdir()}
    copies = {path.name for path in machine.quadlet.parent.glob("*.bak-*")}
    assert kept >= {"2026-11-20-090000", "2026-11-27-090000"}
    assert not kept & {"2026-11-06-090000", "2026-11-13-090000"}
    assert "otel-lgtm.container.bak-2026-09-23" in copies
    assert len(kept) == len(copies) - 1 == 3  # noqa: PLR2004 (OTEL_LGTM_KEEP_BACKUPS' default)


def test_data_is_compared_at_the_same_moment(machine: Machine) -> None:
    """Before and after ask Prometheus for the same window, not for one that moved on."""
    assert machine.update("--yes", "0.44.0").returncode == 0
    asked = [url for url in machine.web.asked if f"{PROXY}/prometheus/api/v1/query?" in url]
    assert len(asked) == 2 * len({url.partition("?")[2] for url in asked}) == 4  # noqa: PLR2004


# ── What makes an update fail ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("what", "left", "said"),
    [
        ("session_id", 11, "Prometheus lost data: 12 sessions before, 11 after"),
        ("[3h]", 0, "Prometheus lost recent data: 340 cost samples"),
        ("unwrap", 3.2, "Loki lost data: today $3.21 before, $3.2 after"),
        ("dash-db", 1, "Grafana lost dashboards: 2 before, 1 after"),
    ],
)
def test_lost_data_fails_the_update(machine: Machine, what: str, left: float, said: str) -> None:
    """Whatever has less than before stops it, with the way back."""
    machine.web.sums_after = {what: left}
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert "To roll back" in result.stderr


def test_short_retention_fails_the_update(machine: Machine) -> None:
    """A Tempo that would delete traces early stops it; the scheduler's look-alike does not."""
    config = TEMPO_CONFIG.replace("8760h0m0s", "336h0m0s")
    machine.web.pages[f"{PROXY}/tempo/status/config"] = (200, config)
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "Tempo keeps traces for 336h0m0s, not the 8760h" in result.stderr


def test_missing_feature_fails_the_update(machine: Machine) -> None:
    """Prometheus has to run with every feature that the container file asks for."""
    machine.configure("Environment=PROMETHEUS_EXTRA_ARGS=--enable-feature=native-histograms")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "not running with --enable-feature=native-histograms" in result.stderr


def test_failed_restart_says_how_to_go_back(machine: Machine) -> None:
    """Any command that fails once the stack was changed prints the way back, not just checks."""
    (machine.fake / "start-fails").touch()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "FAILED after the stack was changed." in result.stderr
    assert "To roll back" in result.stderr


def test_overridden_image_is_noticed(machine: Machine) -> None:
    """With the image set in a drop-in too, the pin has no effect, so it is put back."""
    drop_in = machine.quadlet.with_name("otel-lgtm.container.d") / "image.conf"
    drop_in.parent.mkdir()
    drop_in.write_text(f"[Container]\nImage={IMAGE}:0.43.0\n")
    before = machine.quadlet.read_text()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "quadlet makes no unit that runs it" in result.stderr
    assert machine.quadlet.read_text() == before
    assert not [call for call in machine.lines("calls") if call.startswith("systemctl")]


# ── Before anything changes ───────────────────────────────────────────────────


@pytest.mark.parametrize("pulled", [True, False])
def test_dry_run_changes_nothing(machine: Machine, *, pulled: bool) -> None:
    """Without the image it reads the release's source instead of pulling."""
    if pulled:
        machine.add_image(f"{IMAGE}:0.44.0", "0.44.0")
    before = machine.files()
    result = machine.update("--dry-run", "0.44.0")
    assert result.returncode == 0, result.stderr
    source = "the image" if pulled else "the v0.44.0 source on GitHub"
    assert f"loki prometheus pyroscope tempo (read from {source})" in result.stdout
    assert machine.files() == before
    changing = ("podman pull", "podman tag", "podman rmi", "systemctl")
    assert not [call for call in machine.lines("calls") if call.startswith(changing)]


@pytest.mark.parametrize("answer", ["", "n\n", "yes please\n"])
def test_it_asks_first(machine: Machine, answer: str) -> None:
    """Only an answer that starts with y goes on; no answer at all does not."""
    before = machine.files()
    result = machine.update("0.44.0", stdin=answer)
    if answer.startswith("y"):
        assert result.returncode == 0
        assert machine.running() == "0.44.0"
    else:
        assert result.returncode == 1
        assert "nothing changed" in result.stdout
        assert machine.files() == before


@pytest.mark.parametrize(
    ("args", "status", "said"),
    [
        ((), 2, "usage: otel-lgtm-update"),
        (("latest",), 2, "usage: otel-lgtm-update"),
        (("--force", "0.44.0"), 2, "unknown option: --force"),
        (("0.42.0",), 1, "refusing to downgrade 0.43.0 -> 0.42.0"),
    ],
)
def test_wrong_arguments(machine: Machine, args: tuple[str, ...], status: int, said: str) -> None:
    """A release it cannot take is refused before it asks anything."""
    before = machine.files()
    result = machine.update(*args)
    assert (result.returncode, said in result.stderr) == (status, True), result.stderr
    assert machine.files() == before


def test_unpublished_release(machine: Machine) -> None:
    """A release that Docker Hub does not have is refused."""
    hub = "/hub.docker.com/v2/repositories/grafana/otel-lgtm/tags"
    machine.web.pages[f"{hub}/0.45.0"] = (404, "")
    result = machine.update("--yes", "0.45.0")
    assert result.returncode == 1
    assert f"no image {IMAGE}:0.45.0 on Docker Hub" in result.stderr


@pytest.mark.parametrize(
    ("file", "text", "said"),
    [
        ("run-tempo.sh", "exec ./tempo\n", "the new image ignores TEMPO_EXTRA_ARGS"),
        ("run-prometheus.sh", "exec ./prometheus\n", "the new image ignores PROMETHEUS_EXTRA_ARGS"),
        ("tempo", "2 flag provided but not defined\n", "the new Tempo refuses TEMPO_EXTRA_ARGS"),
        ("grafana-datasources.yaml", "    uid: loki\n", "no Grafana datasource uid 'prometheus'"),
    ],
)
def test_unfit_image(machine: Machine, file: str, text: str, said: str) -> None:
    """An image that no longer honors what the container file relies on stops the update."""
    machine.configure(YEAR, f"Environment=PROMETHEUS_EXTRA_ARGS={FEATURE}")
    (machine.fake / "releases/0.44.0" / file).write_text(text)
    before = machine.quadlet.read_text()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert "nothing changed" in result.stderr
    assert machine.quadlet.read_text() == before
    assert machine.running() == "0.43.0"


def test_untried_tempo_flags_are_said(machine: Machine) -> None:
    """A Tempo that fails for another reason says nothing about its flags: the update goes on."""
    (machine.fake / "releases/0.44.0/tempo").write_text("125 no space left on device\n")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert "could not try it on the new Tempo (exit 125: no space left" in result.stdout


# ── What it reads from the container file ─────────────────────────────────────


def test_settings_of_a_drop_in_count(machine: Machine) -> None:
    """Quadlet merges drop-ins into the unit, so they are read there, not in the file."""
    machine.configure()
    drop_in = machine.quadlet.with_name("otel-lgtm.container.d") / "retention.conf"
    drop_in.parent.mkdir()
    drop_in.write_text(f"[Container]\n{YEAR}\n")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert f"still passed to Tempo ({RETENTION}=8760h)" in result.stdout


def test_quoted_settings_count(machine: Machine) -> None:
    """Several variables on one line, with spaces in their values, reach Tempo as flags."""
    machine.configure(
        f'Environment="PROMETHEUS_EXTRA_ARGS={FEATURE} --storage.tsdb.retention.time=90d"'
        f' "TEMPO_EXTRA_ARGS={RETENTION}=8760h -log.level=warn"'
    )
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    flags = f"{IMAGE}:0.44.0 {RETENTION}=8760h -log.level=warn -version"
    assert [call for call in machine.lines("calls") if call.endswith(flags)]


def test_no_settings_need_no_checks(machine: Machine) -> None:
    """A container file without extra arguments is fine."""
    machine.configure()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert "EXTRA_ARGS" not in result.stdout


def test_names_come_from_the_container_file(machine: Machine, tmp_path: Path) -> None:
    """Another stack is updated without a call that names the usual one."""
    machine.configure("PublishPort=127.0.0.1:3000:3000", "PublishPort=127.0.0.1:4318:4318")
    other = tmp_path / "units/telemetry.container"
    names = {"unit": "telemetry.service", "container": "my-lgtm", "volume": "my-data"}
    machine.stack(other, **names)
    result = machine.update("--yes", "0.44.0", OTEL_LGTM_QUADLET=str(other))
    assert result.returncode == 0, result.stdout + result.stderr
    assert (machine.running("my-lgtm"), machine.running()) == ("0.44.0", "0.43.0")
    assert "localhost/telemetry:rollback-v0.43.0" in machine.images
    assert all(path.name.startswith("my-data-") for path in machine.backups.iterdir())
    usual = re.compile(r"otel-lgtm\.service|lgtm-data|exec otel-lgtm |localhost/otel-lgtm")
    assert not [call for call in machine.lines("calls") if usual.search(call)]


@pytest.mark.parametrize(
    ("settings", "names"),
    [
        ((), "stack.service, container c, volume v"),
        (("ServiceName=custom",), "custom.service, container c, volume v"),
        (("ContainerName=",), "stack.service, container systemd-stack, volume v"),
        (("Volume=v:/data:Z",), "stack.service, container c, volume v"),
        (("Volume=data.volume:/data",), "stack.service, container c, volume systemd-data"),
    ],
)
def test_ways_to_write_the_names(
    machine: Machine, tmp_path: Path, settings: tuple[str, ...], names: str
) -> None:
    """Quadlet has several ways to name a unit, its container and its volume."""
    file = tmp_path / "units/stack.container"
    machine.configure(*settings, file=file, container="c", volume="v")
    file.with_name("data.volume").write_text("[Volume]\n")
    for volume in ("v", "systemd-data"):
        (machine.fake / "volumes" / volume / "grafana/data").mkdir(parents=True)
        (machine.fake / "volumes" / volume / "grafana/data/grafana.db").touch()
    result = machine.update("--dry-run", "0.44.0", OTEL_LGTM_QUADLET=str(file))
    assert result.returncode == 0, result.stderr
    assert f"stack: {names}, Grafana on {machine.web.address}" in result.stdout


@pytest.mark.parametrize("address", ["", "0.0.0.0:"])
def test_port_on_every_address(machine: Machine, address: str) -> None:
    """A port published on every address is asked for on this machine's own."""
    port = f"{address}{machine.web.server.server_port}"
    machine.configure(f"PublishPort={port}:3000", f"PublishPort={port}:4318/tcp")
    result = machine.update("--dry-run", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert f"Grafana on {machine.web.address}" in result.stdout


@pytest.mark.parametrize(
    ("setting", "said"),
    [
        ("PublishPort=127.0.0.1:3000:3000", "expected a port for OTLP over HTTP"),
        ("PublishPort=3000", "expected a port for Grafana"),
        ("Volume=/srv/lgtm:/data", "expected a named volume on /data"),
        ("NoSuchKey=1", "quadlet makes no unit"),
        (f"Image={IMAGE}@sha256:0", "expected exactly one 'Image="),
    ],
)
def test_container_file_it_cannot_use(machine: Machine, setting: str, said: str) -> None:
    """What it needs and does not find stops it at once, and it says what it looked for."""
    machine.configure(setting)
    before = machine.files()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert machine.files() == before


def test_broken_neighbor_is_no_concern(machine: Machine) -> None:
    """Quadlet reports an error for another file; this stack's unit is still made."""
    machine.quadlet.with_name("broken.container").write_text("[Container]\nNoSuchKey=1\n")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr


def test_help_is_the_header() -> None:
    """--help prints the script's own description, up to its last line."""
    # Needs no machine: it stops before it looks at one
    result = command(ROOT / "bin/otel-lgtm-update", "--help")
    assert result.returncode == 0
    assert result.stdout.startswith("otel-lgtm-update — move the telemetry stack")
    assert result.stdout.rstrip().endswith("do not ask before restarting")

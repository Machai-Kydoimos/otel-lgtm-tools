# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""otel-lgtm-update on a made-up machine: what it changes, checks and refuses, and the way back."""

from __future__ import annotations

import os
import re
import signal
import sqlite3
import stat
import tarfile
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from machine import (
    IMAGE,
    LOKI_CONFIG,
    PROXY,
    RETENTION,
    RUNTIME,
    SILENCE,
    TEMPO_CONFIG,
    TRACES,
    UPDATE,
    command,
    keeps,
)

if TYPE_CHECKING:
    from pathlib import Path

    from machine import Machine, Page

FEATURE = "--enable-feature=created-timestamp-zero-ingestion"
STAMP = r"\d{4}-\d\d-\d\d-\d{6}"
# What Tempo answers when it is asked for a time from which it has a block of this format
FOREIGN = "vParquet9 is not a valid block version"


def dashboards(database: Path) -> list[str]:
    """Return the titles in one of the made-up Grafana databases."""
    with closing(sqlite3.connect(database)) as db:
        return [title for (title,) in db.execute("select title from dashboard")]


# ── A whole update ────────────────────────────────────────────────────────────


def test_backups_are_for_their_owner_alone(machine: Machine) -> None:
    """They hold the telemetry, and what podman unshare makes, everyone could read."""
    assert machine.update("--yes", "0.44.0").returncode == 0
    made = (machine.backups, *machine.backups.iterdir())
    modes = [stat.filemode(path.stat().st_mode) for path in made]
    assert modes == ["drwx------", "-rw-------", "-rw-------"]


def test_update_runs_the_new_release(machine: Machine) -> None:
    """It pulls first, restarts once, and changes one line of the container file."""
    before = machine.quadlet.read_text()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Done: otel-lgtm 0.44.0 is running." in result.stdout
    assert "signed by upstream's release workflow" in result.stdout
    assert "update notice refreshed" in result.stdout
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


def test_prune_keeps_the_images_of_other_stacks(machine: Machine, tmp_path: Path) -> None:
    """Another stack's release stays, by its container file, and its way back, by its tag."""
    machine.configure(f"Image={IMAGE}:0.42.0")  # the usual stack, which is not the one updated
    machine.quadlet.with_name("broken.container").write_text("[Container]\nNoSuchKey=1\n")
    other = tmp_path / "units/telemetry.container"
    machine.stack(other, unit="telemetry.service", container="my-lgtm", volume="my-data")
    kept = {f"{IMAGE}:0.42.0", f"{IMAGE}:0.41.2", "localhost/otel-lgtm:rollback-v0.41.2"}
    for name in (*kept, f"{IMAGE}:0.40.0", "localhost/telemetry:rollback-v0.40.0"):
        machine.add_image(name, name.rpartition(":")[2].removeprefix("rollback-v"))
    result = machine.update("--yes", "0.44.0", OTEL_LGTM_QUADLET=str(other))
    assert result.returncode == 0, result.stderr
    assert machine.images == kept | {
        f"{IMAGE}:0.43.0",
        f"{IMAGE}:0.44.0",
        "localhost/telemetry:rollback-v0.43.0",
    }


def test_data_is_compared_at_the_same_moment(machine: Machine) -> None:
    """Before and after ask for the same windows, though the clock has moved on."""
    (machine.fake / "start-is-slow").touch()
    assert machine.update("--yes", "0.44.0").returncode == 0
    asked = Counter(url for url in machine.web.asked if "/query?" in url)
    assert {url.partition("?")[0].rsplit("/")[-4] for url in asked} == {
        "prometheus",
        "loki",
        "tempo",
    }
    assert set(asked.values()) == {2}


# ── What makes an update fail ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("what", "left", "said"),
    [
        ("session_id", 11, "Prometheus lost data: 12 sessions before, 11 after"),
        ("[3h]", 0, "Prometheus lost data: 340 cost samples in the 3 h before"),
        ("unwrap", 3.2, "Loki lost data: today $3.21 before, $3.2 after"),
        ("dash-db", 1, "Grafana lost dashboards: 2 before, 1 after"),
        ("0 days ago", 880, "Tempo lost data: 900 spans in the 24 h up to 2"),
        ("300 days ago", 0, "Tempo lost data: 1200 spans in the 24 h up to 2"),
        ("300 days ago", FOREIGN, f" before, and now it answers: {FOREIGN}\n"),
    ],
)
def test_lost_data_fails_the_update(
    machine: Machine, what: str, left: float | str, said: str
) -> None:
    """Whatever has less than before stops it, with the ways to go on."""
    machine.web.sums_after = {what: left}
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert (
        f"To restart and check 0.44.0 again (this deletes nothing): {UPDATE} 0.44.0"
        in result.stderr
    )
    assert (
        f"To go back to 0.43.0, with Grafana's data of then: {UPDATE} --rollback" in result.stderr
    )


def test_lost_data_is_in_the_backup(machine: Machine) -> None:
    """The command that it prints for this puts one component's data back, and deletes none."""
    machine.web.sums_after = {"unwrap": 0}
    said = machine.update("--yes", "0.44.0").stderr
    (machine.data / "loki/chunks/one").write_text("damaged")
    result = machine.run("bash", "-ec", said.split("with the service stopped:\n")[1])
    assert result.returncode == 0, result.stderr
    assert (machine.data / "loki/chunks/one").read_text() == "loki/chunks"
    (aside,) = machine.data.glob("loki.damaged-*")
    assert (aside / "chunks/one").read_text() == "damaged"


@pytest.mark.parametrize(
    ("blind", "left", "status", "pauses"),
    [(0, 1200, 0, []), (800, 1200, 0, [5, 10, 15]), (0, 0, 1, [5, 10, 15, 30, 60])],
)
def test_tempo_finds_its_blocks_late(
    machine: Machine, blind: int, left: int, status: int, pauses: list[int]
) -> None:
    """It answers before that, as if it had lost everything, so this looks again for 2 minutes."""
    machine.web.blind = blind
    machine.web.sums_after = {"300 days ago": left}
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == status, result.stderr
    waited = [call for call in machine.lines("calls") if call.startswith("sleep")]
    assert waited == [f"sleep {pause}" for pause in pauses]


def test_day_with_lost_traces_is_named(machine: Machine) -> None:
    """The message has the end of the 24 hours whose traces are gone."""
    machine.web.sums_after = {"5 days ago": 0}
    result = machine.update("--yes", "0.44.0")
    counted = [url for url in machine.web.asked if "/api/metrics/" in url]
    newest = max(int(url.rpartition("end=")[2]) for url in counted)
    day = datetime.fromtimestamp(newest, UTC) - timedelta(days=5)
    assert f"Tempo lost data: 70 spans in the 24 h up to {day:%F %H:%M} before" in result.stderr


def test_days_of_traces_that_may_go(machine: Machine) -> None:
    """No loss: what the new settings no longer keep, the oldest day that they do, a few spans."""
    machine.configure(TRACES.replace("8760h", "336h"))
    config = TEMPO_CONFIG.replace("8760h0m0s", "336h0m0s")
    machine.web.pages_after = {f"{PROXY}/tempo/status/config": (200, config)}
    machine.web.sums["13 days ago"] = 50
    machine.web.sums_after = {"300 days ago": 0, "13 days ago": 0, "0 days ago": 895}
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert "965 spans in Tempo (was 970)" in result.stdout


@pytest.mark.parametrize(
    ("after", "status"),
    [
        ({}, 0),
        ({"5 days ago": 70}, 0),
        ({"300 days ago": 0}, 1),
    ],
)
def test_traces_that_tempo_cannot_read(
    machine: Machine, after: dict[str, float | str], status: int
) -> None:
    """Those of before do not stop an update, which may help, but the other days still count."""
    machine.web.sums["5 days ago"] = FOREIGN
    machine.web.sums_after = after
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == status, result.stderr
    assert "2100 spans in Tempo (364d)" in result.stdout
    assert "Tempo answers with an error about 1 of these days" in result.stdout


@pytest.mark.parametrize("answer", [SILENCE, (200, "<title>Log in</title>")])
def test_no_count_from_tempo(machine: Machine, answer: Page) -> None:
    """One that never answers is given up on after the first of the days, not after each."""
    machine.web.pages[f"{PROXY}/tempo/api/metrics/query"] = answer
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "nothing changed" in result.stderr


def test_unknown_retention(machine: Machine) -> None:
    """Without it, nobody knows which days have to stay, so none is compared."""
    machine.configure()
    machine.web.pages[f"{PROXY}/tempo/status/config"] = (200, "target: all\n")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert "shows no retention for the backend worker" in result.stdout
    assert "? spans in Tempo (was ?)" in result.stdout


@pytest.mark.parametrize(
    ("path", "answer", "said"),
    [
        (
            f"{PROXY}/tempo/status/config",
            TEMPO_CONFIG.replace("8760h0m0s", "336h0m0s"),
            "Tempo keeps traces for 336h0m0s, not for the 8760h that the Quadlet sets",
        ),
        (
            RUNTIME,
            keeps("15d"),
            "Prometheus lost data: it keeps metrics for 15d, not for the 1y that the Quadlet sets",
        ),
    ],
)
def test_short_retention_fails_the_update(
    machine: Machine, path: str, answer: str, said: str
) -> None:
    """One that deletes data early stops it; the look-alike of Tempo's scheduler does not."""
    machine.web.pages_after = {path: (200, answer)}
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert f"{UPDATE} --rollback" in result.stderr


@pytest.mark.parametrize(
    ("before", "setting", "after", "days"),
    [
        ("1y", "time=1y", "1y", 364),
        ("15d", "time=1y", "1y", 14),  # as when the setting is new
        ("1y", "time 90d", "90d", 89),
        ("2w or 10GiB", "size=10GB --storage.tsdb.retention.time=336h", "2w or 10GiB", 13),
        ("2w or 10GiB", "time=1y", "1y", 13),
        ("10GiB", "time=1y", "1y", 364),
        ("10GiB", "size=10GB", "10GiB", 14),
    ],
)
def test_sessions_count_as_far_back_as_metrics_are_kept(
    machine: Machine, before: str, setting: str, after: str, days: int
) -> None:
    """By the shorter of the old and the new time, without the oldest day, which may go."""
    machine.configure(f'Environment="PROMETHEUS_EXTRA_ARGS=--storage.tsdb.retention.{setting}"')
    machine.web.pages[RUNTIME] = (200, keeps(before))
    machine.web.pages_after = {RUNTIME: (200, keeps(after))}
    (machine.fake / "releases/0.44.0/prometheus").write_text(f"0 {keeps(after)}\n")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert f"baseline: 12 sessions in Prometheus ({days}d)" in result.stdout
    assert f"kept so far: metrics for {before}, logs for good" in result.stdout
    assert f"Prometheus keeps metrics for {after}\n" in result.stdout
    asked = " ".join(url for url in machine.web.asked if "session_id" in url)
    assert re.findall(r"\[(\w+)\]", asked) == [f"{days}d"] * 2


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((200, LOKI_CONFIG.replace("0s", "744h")), "good"),  # since nothing goes by that
        ((200, LOKI_CONFIG.replace("false", "true")), "good"),  # as 0s means
        ((200, LOKI_CONFIG.replace("false", "true").replace("0s", "744h")), "744h"),
        ((404, ""), "?"),
    ],
)
def test_time_for_which_logs_are_kept(machine: Machine, answer: Page, said: str) -> None:
    """It says so before and after, and goes on without: the container file has no such setting."""
    machine.web.pages[f"{PROXY}/loki/config"] = answer
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert f"kept so far: metrics for 1y, logs for {said}, traces for 8760h0m0s\n" in result.stdout
    assert f"Loki keeps logs for {said}\n" in result.stdout


def test_missing_feature_fails_the_update(machine: Machine) -> None:
    """Prometheus has to run with every feature that the container file asks for."""
    machine.configure("Environment=PROMETHEUS_EXTRA_ARGS=--enable-feature=native-histograms")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "not running with --enable-feature=native-histograms" in result.stderr


@pytest.mark.parametrize(
    ("path", "said"),
    [
        ("/v1/logs", "the collector is not answering on 127.0.0.1:"),
        ("/api/health", "/api/health not ready after 3 minutes"),
        (f"{PROXY}/tempo/api/metrics/query", " before, and now it answers: curl: (28) "),
    ],
)
def test_silent_service_fails_the_update(machine: Machine, path: str, said: str) -> None:
    """One that takes the connection but never answers is given up on, not waited for."""
    machine.web.pages_after = {path: SILENCE}
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr


def test_failed_restart_says_how_to_go_on(machine: Machine) -> None:
    """Any command that fails once the stack was changed says so, not just the checks."""
    (machine.fake / "start-fails").touch()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "FAILED after the stack was changed." in result.stderr
    assert "To go back to 0.43.0" in result.stderr


def test_ctrl_c_says_how_to_go_on(machine: Machine) -> None:
    """Ctrl-C during the restart ends the script by that signal, but not without a word."""
    result = machine.interrupt("--user restart", "--yes", "0.44.0")
    assert result.returncode == -signal.SIGINT
    assert "INTERRUPTED after the stack was changed." in result.stderr
    assert "To go back to 0.43.0" in result.stderr


@pytest.mark.parametrize("how", ["tar fails", "sqlite3 fails", "Ctrl-C"])
def test_failed_backup_does_not_count(machine: Machine, how: str) -> None:
    """Half a backup leaves nothing behind that could push out a good one, not even its name."""
    if how == "tar fails" and os.geteuid() == 0:
        pytest.skip("root can read everything, and CI runs one job as root")
    old = machine.backups / "lgtm-data-v0.42.0-2026-11-06-090000.tar.gz"
    machine.backups.mkdir(parents=True)
    old.touch()
    if how == "tar fails":
        (machine.data / "loki/chunks/one").chmod(0)
    elif how == "sqlite3 fails":
        (machine.data / "grafana/data/grafana.db").write_text("no database, " * 100)
    if how == "Ctrl-C":
        result = machine.interrupt("unshare tar", "--yes", "0.44.0")
        assert "Interrupted; the stack was not changed" in result.stderr
    else:
        result = machine.update("--yes", "0.44.0")
        assert "nothing changed" in result.stderr
    assert result.returncode != 0
    assert list(machine.backups.iterdir()) == [old]
    assert machine.running() == "0.43.0"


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
    assert not list(machine.quadlet.parent.glob("*.bak-*")), "--rollback would go by it"
    assert not [call for call in machine.lines("calls") if call.startswith("systemctl")]


# ── Going back ────────────────────────────────────────────────────────────────


@pytest.fixture
def updated(machine: Machine) -> Machine:
    """Give a machine that was updated to 0.44.0, whose Grafana then migrated its database."""
    assert machine.update("--yes", "0.44.0").returncode == 0
    with closing(sqlite3.connect(machine.data / "grafana/data/grafana.db")) as db, db:
        db.execute("update dashboard set title = 'migrated by 0.44.0'")
    (machine.data / "loki/chunks/two").write_text("sent to 0.44.0")
    (machine.fake / "calls").unlink()
    (machine.fake / "restarted").unlink()
    return machine


def assert_back(machine: Machine) -> None:
    """Check that 0.43.0 runs with Grafana's data of then, and that no data was lost."""
    assert machine.running() == "0.43.0"
    assert f"Image={IMAGE}:0.43.0\n" in machine.quadlet.read_text()
    assert dashboards(machine.data / "grafana/data/grafana.db") == ["of 0.43.0"]
    aside = min(machine.data.glob("grafana.rolled-back-*"))
    assert dashboards(aside / "data/grafana.db") == ["migrated by 0.44.0"]
    assert (machine.data / "loki/chunks/two").exists()
    assert not list(machine.data.glob("rolling-back-*"))


def test_rollback(updated: Machine) -> None:
    """It stops the stack once, only after everything is unpacked, and prunes nothing.

    That it may end with fewer dashboards is what going back means, and no loss.
    """
    images = updated.images
    updated.web.sums_after = {"dash-db": 1}
    result = updated.update("--rollback", "--yes")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Done: otel-lgtm 0.43.0 is running again." in result.stdout
    assert_back(updated)
    assert updated.images == images
    calls = updated.lines("calls")
    stop = calls.index("systemctl --user stop otel-lgtm.service")
    unpacking = [n for n, call in enumerate(calls) if "unshare tar" in call or "unshare cp" in call]
    assert max(unpacking) < stop < calls.index("systemctl --user start otel-lgtm.service")


def test_rollback_by_hand(updated: Machine) -> None:
    """A dry run changes nothing, and the commands that it prints do the same as --rollback."""
    before = updated.files()
    printed = updated.update("--rollback", "--dry-run")
    assert printed.returncode == 0, printed.stderr
    assert updated.files() == before
    result = updated.run("bash", "-ec", printed.stdout.split("by hand\n")[1])
    assert result.returncode == 0, result.stderr
    assert_back(updated)


@pytest.mark.parametrize("answer", ["", "n\n", "y\n"])
def test_rollback_asks_first(updated: Machine, answer: str) -> None:
    """It says what goes back and what stays, and does nothing without a yes."""
    before = updated.files()
    result = updated.update("--rollback", stdin=answer)
    assert "0.44.0 back to 0.43.0, which you ran until the update of 2" in result.stdout
    if answer.startswith("y"):
        assert_back(updated)
    else:
        assert result.returncode == 1
        assert updated.files() == before


def test_rollback_and_forth(updated: Machine) -> None:
    """It goes back one release only; after another update it can go back again."""
    assert updated.update("--rollback", "--yes").returncode == 0
    again = updated.update("--rollback", "--yes")
    assert again.returncode == 1
    assert "the last update came from 0.43.0, and the Quadlet pins 0.43.0" in again.stderr
    assert updated.update("--yes", "0.44.0").returncode == 0
    assert updated.update("--rollback", "--yes").returncode == 0
    assert updated.running() == "0.43.0"


def test_rollback_keeps_later_settings(updated: Machine) -> None:
    """What was changed in the container file since the update stays, and it says so."""
    with updated.quadlet.open("a") as file:
        file.write("Environment=ADDED=later\n")
    result = updated.update("--rollback", "--yes")
    assert "the Quadlet has other changes since then, which stay" in result.stdout
    assert_back(updated)
    assert "Environment=ADDED=later\n" in updated.quadlet.read_text()


def test_rollback_of_a_stack_that_is_down(updated: Machine) -> None:
    """When nothing answers, there is nothing to compare with, but still a way back."""
    updated.web.refused = {"/": 503}
    (updated.fake / "containers/otel-lgtm").unlink()
    result = updated.update("--rollback", "--yes")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "baseline: none, since Grafana does not answer" in result.stdout
    assert_back(updated)


def test_rollback_with_half_a_baseline(updated: Machine) -> None:
    """What broke in the new release must not stop the way back; what still answers counts."""
    updated.web.refused = {f"{PROXY}/loki": 502, f"{PROXY}/tempo/api": 502}
    result = updated.update("--rollback", "--yes")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "12 sessions in Prometheus (was 12)" in result.stdout
    assert "Loki today $3.21 (was $?), 2170 spans in Tempo (was ?)" in result.stdout
    assert_back(updated)


def test_rollback_leaves_a_journal_behind(machine: Machine) -> None:
    """SQLite would apply a journal that lies next to the database, and so damage the snapshot."""
    journal = machine.data / "grafana/data/grafana.db-journal"
    machine.web.sums_after = {"dash-db": 0}
    journal.touch()
    assert "Grafana lost dashboards" in machine.update("--yes", "0.44.0").stderr
    assert machine.update("--rollback", "--yes").returncode == 0
    assert not journal.exists()


def test_rollback_with_the_tag_only(updated: Machine) -> None:
    """The tag that the update gave the old image is enough."""
    (updated.fake / "images" / f"{IMAGE}:0.43.0".replace("/", "%")).unlink()
    assert updated.update("--rollback", "--yes").returncode == 0
    assert_back(updated)


@pytest.mark.parametrize(
    ("damage", "said"),
    [
        ("remove *.bak-*", "cannot go back: no update has left a copy of"),
        ("remove *.tar.gz", "left a copy of the Quadlet, but its backup is not in"),
        ("remove *.grafana.db", "left a copy of the Quadlet, but its backup is not in"),
        ("remove *0.43.0", f"0.43.0 is gone; to get it: podman pull {IMAGE}:0.43.0"),
        ("cut *.tar.gz", "cannot read Grafana's data in"),
        ("cut *.grafana.db", "grafana.db is damaged"),
        ("replace tempo", "the Tempo of 0.43.0 refuses TEMPO_EXTRA_ARGS"),
        ("replace prometheus", "the Prometheus of 0.43.0 refuses PROMETHEUS_EXTRA_ARGS"),
    ],
)
def test_no_way_back(updated: Machine, damage: str, said: str) -> None:
    """What a rollback needs is checked before it touches the stack."""
    how, _, pattern = damage.partition(" ")
    release = updated.fake / "releases/0.43.0"
    for folder in (updated.quadlet.parent, updated.backups, updated.fake / "images", release):
        for path in folder.glob(pattern):
            if how == "remove":
                path.unlink()
            elif how == "cut":
                path.write_bytes(path.read_bytes()[:200])
            else:
                path.write_text("2 flag provided but not defined\n")
    before = updated.files()
    result = updated.update("--rollback", "--yes")
    assert (result.returncode, said in result.stderr) == (1, True), result.stderr
    assert updated.files() == before
    assert not [call for call in updated.lines("calls") if call.startswith("systemctl")]


def test_rollback_that_does_not_start(updated: Machine) -> None:
    """Once all is back in place, starting it over would not help, so it names the log."""
    (updated.fake / "start-fails").touch()
    result = updated.update("--rollback", "--yes")
    assert result.returncode == 1
    assert "The Quadlet pins 0.43.0 again" in result.stderr
    assert "journalctl --user -u otel-lgtm.service" in result.stderr


def test_rollback_stopped_halfway_starts_over(updated: Machine) -> None:
    """At its worst moment Grafana's folder is gone; the next run still ends well."""
    result = updated.interrupt("grafana.rolled-back", "--rollback", "--yes")
    assert result.returncode == -signal.SIGINT
    assert not (updated.data / "grafana").exists()
    assert f"The rollback did not finish. To do it again: {UPDATE} --rollback" in result.stderr
    assert updated.update("--rollback", "--yes").returncode == 0
    assert_back(updated)


@pytest.mark.parametrize("earlier", [True, False])
def test_updating_to_the_release_that_runs(updated: Machine, *, earlier: bool) -> None:
    """That restarts and checks it, as after a failed check, and leaves the way back alone."""
    if earlier:
        updated.add_image(f"{IMAGE}:0.42.0", "0.42.0")
        for day in ("06", "13", "20"):
            (updated.backups / f"lgtm-data-v0.42.0-2026-11-{day}-090000.tar.gz").touch()
    images, backups = updated.images, set(updated.backups.iterdir())
    result = updated.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert "To go back to 0.43.0" in result.stdout
    assert updated.images >= images
    assert set(updated.backups.iterdir()) > backups
    assert updated.update("--rollback", "--yes").returncode == 0
    assert_back(updated)


def test_no_older_release(machine: Machine) -> None:
    """A stack that was never updated has no way back, and a failed restart says so."""
    (machine.fake / "start-fails").touch()
    result = machine.update("--yes", "0.43.0")
    assert result.returncode == 1
    assert "There is no older release to go back to: no update has left a copy" in result.stderr


def test_way_back_of_another_stack(machine: Machine, tmp_path: Path) -> None:
    """The command that an update prints names the stack that it updated."""
    other = tmp_path / "other units/telemetry.container"
    machine.stack(other, unit="telemetry.service", container="my-lgtm", volume="my-data")
    env = {"OTEL_LGTM_QUADLET": str(other), "OTEL_LGTM_BACKUPS": str(tmp_path / "other backups")}
    printed = machine.update("--yes", "0.44.0", **env).stdout
    assert machine.running("my-lgtm") == "0.44.0"
    command_line = printed.split("with Grafana's data of then: ")[1].strip()
    assert machine.run("bash", "-c", f"{command_line} --yes").returncode == 0
    assert (machine.running("my-lgtm"), machine.running()) == ("0.43.0", "0.43.0")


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
    assert "signed by upstream's release workflow" in result.stdout
    for part in ("Prometheus", "Loki", "Tempo"):
        tried = f"   its {part} accepts it"
        untried = f"   [dry-run] the update also tries it on its {part}\n"
        assert (tried if pulled else untried) in result.stdout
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
        (("--rollback", "0.42.0"), 2, "usage: otel-lgtm-update"),
        (("0.42.0",), 1, "refusing to downgrade 0.43.0 -> 0.42.0"),
    ],
)
def test_wrong_arguments(machine: Machine, args: tuple[str, ...], status: int, said: str) -> None:
    """A release it cannot take is refused before it asks anything."""
    before = machine.files()
    result = machine.update(*args)
    assert (result.returncode, said in result.stderr) == (status, True), result.stderr
    assert machine.files() == before


@pytest.mark.parametrize("program", ["jq", "sqlite3"])
def test_missing_program(machine: Machine, program: str) -> None:
    """It says at once what it lacks, not halfway through."""
    result = machine.update("--dry-run", "0.44.0", PATH=machine.path_without(program))
    assert result.returncode == 1
    assert f"{program} is needed, and is not installed" in result.stderr


@pytest.mark.parametrize(
    "refused",
    [
        "/api/search",
        *(f"{PROXY}/{part}" for part in ("prometheus/api/v1/query", "prometheus/api/v1/status")),
        *(f"{PROXY}/{part}" for part in ("loki", "tempo/api", "tempo/status")),
    ],
)
def test_data_that_it_cannot_read(machine: Machine, refused: str) -> None:
    """The checks after the update would fail too, on a stack that it had changed by then."""
    machine.web.refused = {refused: 401}
    before = machine.files()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert "(does it ask for a login?); nothing changed" in result.stderr
    assert machine.files() == before


def test_update_of_a_stack_that_is_down(machine: Machine) -> None:
    """The new release may be what repairs it, so this goes on, but says what it cannot tell."""
    machine.web.refused = {"/api/": 503, "/v1/": 503}  # but not Docker Hub
    (machine.fake / "containers/otel-lgtm").unlink()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert "nothing will tell whether data was lost" in result.stdout
    assert machine.running() == "0.44.0"


HUB = "/hub.docker.com/v2/repositories/grafana/otel-lgtm/tags"


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((404, ""), f"no image {IMAGE}:0.44.0 on Docker Hub"),
        ((503, ""), f"Docker Hub answered HTTP 503 about {IMAGE}:0.44.0"),
        (SILENCE, f"cannot reach Docker Hub to look for {IMAGE}:0.44.0"),
    ],
)
def test_no_image_to_pull(machine: Machine, answer: Page, said: str) -> None:
    """Only a 404 means that there is no such release; an outage is told apart from it."""
    machine.web.pages[f"{HUB}/0.44.0"] = answer
    before = machine.files()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert machine.files() == before


@pytest.mark.parametrize("release", ["0.43.0", "0.44.0"])
def test_no_need_for_docker_hub(machine: Machine, release: str) -> None:
    """With the image here already an outage stops nothing, and what runs is not pulled at all."""
    machine.add_image(f"{IMAGE}:0.44.0", "0.44.0")
    machine.web.pages[f"{HUB}/{release}"] = (503, "")
    (machine.fake / "registry-is-down").touch()
    result = machine.update("--yes", release)
    assert result.returncode == 0, result.stderr
    assert machine.running() == release
    new = [call for call in machine.lines("calls") if call.startswith(("podman pull", "cosign"))]
    assert bool(new) == (release == "0.44.0")


@pytest.mark.parametrize(
    ("file", "text", "said"),
    [
        ("signature-error", "no signatures found", f"signed {IMAGE}:0.44.0 (no signatures found)"),
        ("signed", "sha256:another", "not the one that upstream signed as 0.44.0, sha256:another"),
    ],
)
def test_wrong_signature(machine: Machine, file: str, text: str, said: str) -> None:
    """An image that upstream did not sign, or signed as something else, never gets to run."""
    (machine.fake / "releases/0.44.0" / file).write_text(text)
    before = machine.quadlet.read_text()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert machine.quadlet.read_text() == before
    assert machine.running() == "0.43.0"


def test_signature_is_not_a_must(machine: Machine) -> None:
    """Without cosign the update goes on, but says that it did not check."""
    result = machine.update("--yes", "0.44.0", PATH=machine.path_without("cosign"))
    assert result.returncode == 0, result.stderr
    assert "signature not checked, since cosign is not installed" in result.stdout


def test_failed_pull(machine: Machine) -> None:
    """A pull that fails halfway changes nothing."""
    (machine.fake / "registry-is-down").touch()
    before = machine.files()
    result = machine.update("--yes", "0.44.0")
    assert (result.returncode, "pull failed; nothing changed" in result.stderr) == (1, True)
    assert machine.files() == before


@pytest.mark.parametrize(
    ("file", "text", "said"),
    [
        ("run-tempo.sh", "exec ./tempo\n", "0.44.0 ignores TEMPO_EXTRA_ARGS"),
        ("run-loki.sh", "exec ./loki\n", "0.44.0 ignores LOKI_EXTRA_ARGS"),
        ("run-prometheus.sh", "exec ./prometheus\n", "0.44.0 ignores PROMETHEUS_EXTRA_ARGS"),
        ("tempo", "2 flag not defined\n", "Tempo of 0.44.0 refuses TEMPO_EXTRA_ARGS: flag not"),
        ("loki", "1 invalid\n", "Loki of 0.44.0 refuses LOKI_EXTRA_ARGS: invalid"),
        ("prometheus", "1 unknown\n", "Prometheus of 0.44.0 refuses PROMETHEUS_EXTRA_ARGS: unkno"),
        ("prometheus", f"0 {keeps('15d')}\n", "would keep metrics for 15d, not for the 1y that"),
        ("prometheus", '0 {"data": {}}\n', "would keep metrics for ?, not for the 1y that"),
        ("grafana-datasources.yaml", "    uid: loki\n", "no Grafana datasource uid 'prometheus'"),
    ],
)
def test_unfit_image(machine: Machine, file: str, text: str, said: str) -> None:
    """An image that no longer honors what the container file relies on stops the update."""
    (machine.fake / "releases/0.44.0" / file).write_text(text)
    before = machine.quadlet.read_text()
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 1
    assert said in result.stderr
    assert "nothing changed" in result.stderr
    assert machine.quadlet.read_text() == before
    assert machine.running() == "0.43.0"


@pytest.mark.parametrize("part", ["prometheus", "loki", "tempo"])
def test_untried_flags_are_said(machine: Machine, part: str) -> None:
    """When podman cannot run a program, that says nothing about its flags: the update goes on."""
    (machine.fake / "releases/0.44.0" / part).write_text("125 no space left on device\n")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert f"could not try it on its {part.title()} (exit 125: no space left" in result.stdout


# ── What it reads from the container file ─────────────────────────────────────


def test_settings_of_a_drop_in_count(machine: Machine) -> None:
    """Quadlet merges drop-ins into the unit, so they are read there, not in the file."""
    machine.configure()
    drop_in = machine.quadlet.with_name("otel-lgtm.container.d") / "retention.conf"
    drop_in.parent.mkdir()
    drop_in.write_text(f"[Container]\n{TRACES}\n")
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    assert f"still passed to Tempo ({RETENTION}=8760h)" in result.stdout


def test_quoted_settings_count(machine: Machine) -> None:
    """Several variables on one line, with spaces in their values, reach the programs whole."""
    metrics = f"PROMETHEUS_EXTRA_ARGS={FEATURE} --storage.tsdb.retention.time=1y"
    traces = f"TEMPO_EXTRA_ARGS={RETENTION}=8760h -log.level=warn"
    machine.configure(f'Environment="{metrics}" "{traces}"')
    result = machine.update("--yes", "0.44.0")
    assert result.returncode == 0, result.stderr
    calls = "\n".join(machine.lines("calls"))
    assert f" --env {metrics} --entrypoint bash {IMAGE}:0.44.0 -c " in calls
    assert f" --env {traces} -version --entrypoint /otel-lgtm/run-tempo.sh {IMAGE}:0.44.0" in calls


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
    usual = re.compile(r"otel-lgtm(-update-check)?\.service|lgtm-data|exec otel-lgtm |st/otel-lgtm")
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
    result = command(UPDATE, "--help")
    assert result.returncode == 0
    assert result.stdout.startswith("otel-lgtm-update — move a telemetry stack")
    assert result.stdout.rstrip().endswith("has tagged for its rollback.")

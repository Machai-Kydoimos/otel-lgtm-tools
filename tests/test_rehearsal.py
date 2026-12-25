# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""The updater on real stacks: throwaway ones, with names, ports and volumes of their own.

    uv run pytest -m rehearsal

A usual run leaves this out: it takes minutes, and needs systemd, rootless Podman and two releases
of the image. It updates from the second newest release here to the newest, so to rehearse the
update to another one, pull that first. The updater reaches podman, systemctl and curl through
tests/guards, which refuse whatever is not the throwaway stack's. So a mistake fails the rehearsal,
instead of touching a live stack.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socket
import threading
import time
from contextlib import closing
from functools import reduce
from http.client import HTTPConnection, HTTPException
from itertools import chain, pairwise
from operator import getitem
from pathlib import Path
from typing import TYPE_CHECKING, override
from urllib.parse import urlencode

import pytest

from machine import (
    CHARTS,
    DASHBOARD,
    IMAGE,
    LOGS,
    METRICS,
    PROXY,
    ROOT,
    TRACES,
    UPDATE,
    command,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from machine import Result

pytestmark = pytest.mark.rehearsal

GUARDS = ROOT / "tests" / "guards"
OK = 200
BEFORE, AFTER = "Made before the update", "Made after the update"
NAMES = ("one", "two", "three")  # the sessions'
HOUR, DAY = 3600, 86400
ENDED = {"yesterday": DAY, "long ago": 300 * DAY}  # sessions that send no more, and their age
# How old some spans are when they are sent, so that there are days to compare
AGES = (2 * HOUR, DAY + 2 * HOUR, 5 * DAY, 300 * DAY)


def ask(address: str, path: str, body: object = None) -> tuple[int, str]:
    """Ask a local server for something, or send it a body; a status of 0 means no answer."""
    with closing(HTTPConnection(address, timeout=5)) as connection:
        try:
            if body is None:
                connection.request("GET", path)
            else:
                headers = {"Content-Type": "application/json"}
                connection.request("POST", path, json.dumps(body), headers)
            response = connection.getresponse()
            return response.status, response.read().decode()
        except (OSError, HTTPException):
            return 0, ""


def free_address() -> str:
    """Return a local address that nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{probe.getsockname()[1]}"


def attributes(**values: str) -> list[object]:
    """Write attributes the way OTLP has them, with "_" for the dots in their names."""
    return [
        {"key": key.replace("_", "."), "value": {"stringValue": value}}
        for key, value in values.items()
    ]


SOURCE = {"attributes": attributes(service_name="claude-code")}


def traces(moments: list[float]) -> object:
    """Return one trace of one span for each of these moments."""
    spans = [
        {
            "traceId": secrets.token_hex(16),
            "spanId": secrets.token_hex(8),
            "name": "claude_code.interaction",
            "kind": 1,
            "startTimeUnixNano": str(int(at * 1e9)),
            "endTimeUnixNano": str(int(at * 1e9)),
        }
        for at in moments
    ]
    return {"resourceSpans": [{"resource": SOURCE, "scopeSpans": [{"spans": spans}]}]}


class Sessions(threading.Thread):
    """Three made-up Claude Code sessions, which keep sending during an update as real ones do."""

    def __init__(self, address: str) -> None:
        """Get ready to send to a collector."""
        super().__init__(daemon=True)
        self.address = address
        self.began = time.time()
        self.accepted: list[float] = []
        self.done = threading.Event()

    @override
    def run(self) -> None:
        """Send one event of each kind for each session, ten times a second."""
        turn = 0
        while not self.done.wait(0.1):
            turn += 1
            at = time.time()
            events = {
                "metrics": self.metrics(at, turn / 100),
                "logs": self.logs(at),
                "traces": traces([at] * len(NAMES)),
            }
            if all(ask(self.address, f"/v1/{kind}", it)[0] == OK for kind, it in events.items()):
                self.accepted.append(at)

    def metrics(self, at: float, cost: float) -> object:
        """Return what each session has cost so far."""
        points = [
            {
                "attributes": attributes(session_id=name),
                "startTimeUnixNano": str(int(self.began * 1e9)),
                "timeUnixNano": str(int(at * 1e9)),
                "asDouble": cost,
            }
            for name in NAMES
        ]
        total = {"aggregationTemporality": 2, "isMonotonic": True, "dataPoints": points}
        metric = {"name": "claude_code.cost.usage", "unit": "USD", "sum": total}
        return {"resourceMetrics": [{"resource": SOURCE, "scopeMetrics": [{"metrics": [metric]}]}]}

    def logs(self, at: float) -> object:
        """Return one request to the API for each session."""
        cost = {"key": "cost_usd", "value": {"stringValue": "0.01"}}
        records = [
            {
                "timeUnixNano": str(int(at * 1e9)),
                "body": {"stringValue": "claude_code.api_request"},
                "attributes": [*attributes(event_name="api_request", session_id=name), cost],
            }
            for name in NAMES
        ]
        return {"resourceLogs": [{"resource": SOURCE, "scopeLogs": [{"logRecords": records}]}]}

    def silence(self, since: float) -> float:
        """Return the longest time for which nothing was accepted, in seconds."""
        times = [at for at in self.accepted if at >= since]
        return max(later - earlier for earlier, later in pairwise(times))


class Stack:
    """A throwaway stack, on the second newest release of the image that is here."""

    def __init__(self, name: str, folder: Path) -> None:
        """Choose names, ports and releases, and take away what an earlier run left."""
        tags = command("podman", "images", "--format", "{{.Tag}}", IMAGE).stdout.split()
        # An image with a second name is listed twice
        releases = [tag for tag in set(tags) if re.fullmatch(r"\d+\.\d+\.\d+", tag)]
        releases.sort(key=lambda tag: [int(part) for part in tag.split(".")])
        if len(releases) < 2:  # noqa: PLR2004
            pytest.fail(f"this needs two releases: podman pull {IMAGE}:… (here: {releases})")
        self.old, self.new = releases[-2:]
        self.name = name
        self.unit = f"{name}.service"
        self.volume = f"{name}-data"
        self.grafana, self.otlp = free_address(), free_address()
        runtime = os.environ["XDG_RUNTIME_DIR"]
        # Quadlet reads this folder too, and it is gone after a reboot
        self.quadlet = Path(runtime) / "containers/systemd" / f"{name}.container"
        self.folder = folder
        self.refused = folder / "refused"
        (folder / "home").mkdir()
        self.env = {
            "PATH": f"{GUARDS}:{os.environ['PATH']}",
            "HOME": str(folder / "home"),  # nothing there, should a script use its usual paths
            "XDG_RUNTIME_DIR": runtime,
            "LC_ALL": "C.UTF-8",
            "OTEL_LGTM_QUADLET": str(self.quadlet),
            "OTEL_LGTM_BACKUPS": str(folder / "backups"),
            # For the guards, under names that the updater does not use itself
            "GUARD_HOME": str(Path.home()),
            "GUARD_REFUSED": str(self.refused),
            "GUARD_STACK": name,
            "GUARD_IMAGE": IMAGE,
            "GUARD_RELEASES": f"{self.old} {self.new}",
            "GUARD_GRAFANA": self.grafana,
            "GUARD_OTLP": self.otlp,
        }
        self.sessions = Sessions(self.otlp)
        self.old_moments: list[float] = []
        self.remove()

    def configure(self, release: str, *settings: str) -> None:
        """Write the container file for a release, Tempo's configuration, and a drop-in."""
        image = f"{IMAGE}:{release}"
        name = "tempo-config.yaml"
        shipped = command("podman", "run", "--rm", "--entrypoint=cat", image, f"/otel-lgtm/{name}")
        assert shipped.returncode == 0, shipped.stderr
        # Otherwise Tempo files what is older than 2 minutes under the time at which it came
        slack = "live_store:\n  wal:\n    ingestion_time_range_slack: 8760h\n"
        (self.folder / name).write_text(f"{shipped.stdout}\n{slack}")
        extra = self.quadlet.with_name(f"{self.quadlet.name}.d")
        extra.mkdir(parents=True)
        self.quadlet.write_text(f"""\
[Unit]
Description=Throwaway telemetry stack, from the tests of otel-lgtm-tools

[Container]
ContainerName={self.name}
Image={image}
PublishPort={self.grafana}:3000
PublishPort={self.otlp}:4318
Volume={self.folder / name}:/otel-lgtm/{name}:ro,Z
Volume={self.volume}:/data
{METRICS}
{LOGS}
{CHARTS}

[Service]
Restart=on-failure
""")
        (extra / "extra.conf").write_text("\n".join(["[Container]", TRACES, *settings, ""]))

    def start(self) -> None:
        """Start the stack, have the sessions send to it, and wait until all of that is there."""
        self.configure(self.old)
        self.add_ended_sessions()
        self.must("systemctl", "--user", "daemon-reload")
        self.must("systemctl", "--user", "start", self.unit)
        self.wait(f"{PROXY}/tempo/ready")
        at = time.time()
        self.old_moments = [at - age for age in AGES]
        assert ask(self.otlp, "/v1/traces", traces(self.old_moments * 50))[0] == OK
        self.sessions.start()
        self.wait_for_telemetry()
        self.add_dashboard(BEFORE)

    def add_ended_sessions(self) -> None:
        """Have the volume know of sessions of the past, in finished blocks of metrics.

        Prometheus takes samples of that age no other way. It counts its retention back from the
        newest of these blocks, so without a recent one it would never delete the old one.
        """
        make = "prometheus/promtool tsdb create-blocks-from openmetrics /tmp/one /data/prometheus"
        lines = ["mkdir -p /data/prometheus"]
        for name, age in ENDED.items():
            sample = f'claude_code_cost_usage_USD_total{{session_id="{name}"}} 1'
            metrics = f"# TYPE claude_code_cost_usage_USD counter\n{sample} {time.time() - age:.0f}"
            lines += [f"echo '{metrics}\n# EOF' >/tmp/one", make]
        self.must(
            *("podman", "run", "--rm", "-v", f"{self.volume}:/data", "--entrypoint", "bash"),
            *(f"{IMAGE}:{self.old}", "-ec", "\n".join(lines)),
        )

    def remove(self) -> None:
        """Take away all that has this stack's name."""
        command("systemctl", "--user", "stop", self.unit, timeout=60)
        for path in self.quadlet.parent.glob(f"{self.quadlet.name}*"):
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        if self.quadlet.parent.exists() and not any(self.quadlet.parent.iterdir()):
            self.quadlet.parent.rmdir()
        command("systemctl", "--user", "daemon-reload")
        command("systemctl", "--user", "reset-failed", self.unit)
        if command("podman", "volume", "exists", self.volume).returncode == 0:
            self.must("podman", "volume", "rm", self.volume)
        for image in self.images():
            self.must("podman", "rmi", image)

    def must(self, *argv: str) -> None:
        """Run a command of the test's own, not of the scripts', that has to work."""
        result = command(*argv, timeout=300)
        assert result.returncode == 0, result.stderr

    def images(self) -> list[str]:
        """Return the images that are tagged for this stack."""
        names = command("podman", "images", "--format", "{{.Repository}}:{{.Tag}}").stdout.split()
        return [name for name in names if name.startswith(f"localhost/{self.name}:")]

    def note(self, text: str) -> None:
        """Write something to the rehearsal's log, which stays in the test's temporary folder."""
        with (self.folder / "log").open("a") as log:
            log.write(text)

    def run(self, *argv: str | Path, **env: str) -> Result:
        """Run a command as the owner of this stack would, through the guards."""
        result = command(*argv, env=self.env | env, timeout=400)
        self.note(f"$ {' '.join(map(str, argv))}\n{result.stdout}{result.stderr}")
        self.note(f"exit {result.returncode}\n\n")
        return result

    def update(self, *args: str, **env: str) -> Result:
        """Run otel-lgtm-update."""
        return self.run(UPDATE, *args, **env)

    def wait(self, path: str, *keys: str) -> None:
        """Wait until Grafana answers this path, and something is under these keys."""
        patience = time.monotonic() + 120
        while True:
            status, answer = ask(self.grafana, path)
            if status == OK and (not keys or reduce(getitem, keys, json.loads(answer))):
                return
            assert time.monotonic() < patience, f"nothing in {path}: {status} {answer}"
            time.sleep(0.5)

    def wait_for_telemetry(self) -> None:
        """Wait until each part of the stack has what was sent, and Tempo all of the old spans."""
        query = urlencode({"query": "claude_code_cost_usage_USD_total"})
        self.wait(f"{PROXY}/prometheus/api/v1/query?{query}", "data", "result")
        events = '{service_name="claude-code"} | event_name="api_request"'
        query = urlencode({"query": f"count_over_time({events} [1h])"})
        self.wait(f"{PROXY}/loki/loki/api/v1/query?{query}", "data", "result")
        query = urlencode({"q": '{resource.service.name="claude-code"}'})
        self.wait(f"{PROXY}/tempo/api/search?{query}", "traces")
        # It counts those once they are on the volume, half a minute after they came, and after a
        # restart once it has found them there
        patience = time.monotonic() + 90
        while self.old_spans() != [50] * len(AGES):
            assert time.monotonic() < patience, f"old spans: {self.old_spans()}"
            time.sleep(1)

    def spans(self, start: float, end: float) -> int:
        """Count the spans between two moments."""
        query = '{resource.service.name="claude-code"} | count_over_time()'
        window = urlencode({"q": query, "start": int(start), "end": int(end)})
        status, answer = ask(self.grafana, f"{PROXY}/tempo/api/metrics/query?{window}")
        assert status == OK, answer
        series = json.loads(answer).get("series") or [{}]
        return int(series[0].get("value", 0))

    def old_spans(self) -> list[int]:
        """Count the spans that were sent with an old date, by age."""
        return [self.spans(at - HOUR / 2, at + HOUR / 2) for at in self.old_moments]

    def running(self) -> str:
        """Return the release that the container runs."""
        result = command("podman", "exec", self.name, "printenv", "LGTM_VERSION")
        return result.stdout.strip().removeprefix("v")

    def add_dashboard(self, title: str) -> None:
        """Make an empty dashboard."""
        status, said = ask(self.grafana, "/api/dashboards/db", {"dashboard": {"title": title}})
        assert status == OK, said

    def dashboards(self) -> set[str]:
        """Return which of the two dashboards made here there are."""
        _, found = ask(self.grafana, "/api/search?type=dash-db")
        return {dashboard["title"] for dashboard in json.loads(found)} & {BEFORE, AFTER}

    def panels(self) -> dict[str, float]:
        """Ask all that our dashboard asks over a year, and add up what each panel gets."""
        now = int(time.time())
        year = {"from": str((now - 364 * DAY) * 1000), "to": str((now + 60) * 1000)}
        sums = {}
        for panel in json.loads(DASHBOARD.read_text())["panels"]:
            how = {"intervalMs": DAY * 1000, "maxDataPoints": 366}
            queries = [how | {"datasource": panel["datasource"]} | it for it in panel["targets"]]
            status, said = ask(self.grafana, "/api/ds/query", {"queries": queries, **year})
            assert status == OK, f"{panel['title']}: {said}"
            results = json.loads(said)["results"].values()
            columns = [frame["data"]["values"][1:] for it in results for frame in it["frames"]]
            sums[panel["title"]] = round(sum(value or 0 for value in chain(*chain(*columns))), 2)
        return sums


@pytest.fixture
def stack(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Stack]:
    """Choose a stack that is named after the test, for it to start, and leave nothing of it."""
    made = Stack(f"otel-lgtm-{request.node.originalname.replace('_', '-')}", tmp_path)
    try:
        yield made
    finally:
        made.sessions.done.set()
        made.remove()
    refused = made.refused.read_text() if made.refused.exists() else ""
    assert not refused, f"the guards refused:\n{refused}"


def baseline(result: Result) -> list[float]:
    """Return the figures that the updater read before it changed anything.

    All have to be there, or comparing them would show nothing. The dashboards are left out, since
    a rollback brings back fewer.
    """
    some = r"([1-9]\d*)"
    found = re.search(
        rf"baseline: 5 sessions in Prometheus \(364d\), {some} cost samples in its last 3 h, "
        rf"[1-9]\d* dashboards, Loki today \$(\d+\.\d+), {some} spans in Tempo \(364d\)",
        result.stdout,
    )
    assert found, result.stdout + result.stderr
    return [float(figure) for figure in found.groups()]


def check_gap(stack: Stack, result: Result, since: float) -> None:
    """See whether the time that the updater names is the one for which sessions got no answer."""
    [said] = re.findall(r"collector receiving again after ([\d.]+) s", result.stdout)
    silence = stack.sessions.silence(since)
    stack.note(f"the sessions got no answer for {silence:.1f} s\n\n")
    assert abs(float(said) - silence) < 2  # noqa: PLR2004


def test_failed_update_and_rollback(stack: Stack) -> None:
    """An update that fails its last check, the rollback that it names, and a second try."""
    stack.start()
    result = stack.update("--yes", stack.new, GUARD_FORGETFUL=stack.new)
    assert all(baseline(result))
    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        "Tempo keeps traces for 336h0m0s, not for the 8760h that the Quadlet sets" in result.stderr
    )
    assert stack.running() == stack.new
    stack.add_dashboard(AFTER)

    [printed] = re.findall(r"^To go back to .*?: (.*)$", result.stderr, re.MULTILINE)
    began = time.time()
    result = stack.run("bash", "-c", f"{printed} --yes")
    assert all(baseline(result))
    assert result.returncode == 0, result.stdout + result.stderr
    assert stack.running() == stack.old
    assert stack.dashboards() == {BEFORE}
    assert stack.old_spans() == [50] * len(AGES)
    check_gap(stack, result, began)

    result = stack.update("--yes", stack.new)
    assert result.returncode == 0, result.stdout + result.stderr
    assert stack.running() == stack.new
    assert stack.dashboards() == {BEFORE}
    assert stack.old_spans() == [50] * len(AGES)


def test_update_and_rollback_by_hand(stack: Stack) -> None:
    """An update that passes, then the way back by the commands that a dry run prints."""
    stack.start()
    older = f"localhost/{stack.name}:rollback-v0.1.0"
    stack.must("podman", "tag", f"{IMAGE}:{stack.old}", older)
    began = time.time()
    result = stack.update("--yes", stack.new)
    before = baseline(result)
    assert result.returncode == 0, result.stdout + result.stderr
    assert stack.running() == stack.new
    check_gap(stack, result, began)
    made = list((stack.folder / "backups").iterdir())
    assert made
    assert not any(path.stat().st_mode & 0o077 for path in made), "others can read the backups"
    # Pruning takes a name away, not the image that has others
    assert stack.images() == [f"localhost/{stack.name}:rollback-v{stack.old}"]
    assert command("podman", "image", "exists", f"{IMAGE}:{stack.old}").returncode == 0
    stack.add_dashboard(AFTER)
    # The sessions go on, so what the charts show of the cost is between the totals before and after
    earlier, later = stack.panels(), stack.panels()
    total = "Cost (last 24h)"
    for chart in ("Cost by model", "Cost by effort level", "Cost by source (main/subagent/aux)"):
        assert 0 < earlier[total] <= earlier[chart] <= later[total]

    result = stack.update("--rollback", "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    _, _, commands = result.stdout.partition(" by hand\n")
    result = stack.run("bash", "-ec", commands)
    assert result.returncode == 0, result.stdout + result.stderr
    stack.wait_for_telemetry()
    assert stack.running() == stack.old
    assert stack.dashboards() == {BEFORE}
    after = baseline(stack.update("--dry-run", stack.new))
    assert all(now >= then for now, then in zip(after, before, strict=True)), (before, after)


@pytest.mark.parametrize(
    ("setting", "said"),
    [
        ("PROMETHEUS_EXTRA_ARGS=--no-such-flag", "unknown long flag '--no-such-flag'"),
        ("PROMETHEUS_EXTRA_ARGS=--storage.tsdb.retention.time=1year", 'unknown unit "year"'),
        ("LOKI_EXTRA_ARGS=-no-such-flag", "flag provided but not defined: -no-such-flag"),
        ("LOKI_EXTRA_ARGS=-compactor.retention-enabled", "invalid compactor config"),
        ("TEMPO_EXTRA_ARGS=-no-such-flag", "flag provided but not defined: -no-such-flag"),
    ],
)
def test_setting_that_a_program_refuses(stack: Stack, setting: str, said: str) -> None:
    """The program says so itself, before anything is changed."""
    # With the newest release pinned, there is no signature to check, which takes seconds
    stack.configure(stack.new, f"Environment={setting}")
    stack.must("podman", "volume", "create", stack.volume)
    result = stack.update("--dry-run", stack.new)
    assert result.returncode == 1, result.stdout + result.stderr
    part, _, _ = setting.partition("_EXTRA_ARGS=")
    assert f"the {part.title()} of {stack.new} refuses {part}_EXTRA_ARGS: " in result.stderr
    assert said in result.stderr
    assert "nothing changed" in result.stderr

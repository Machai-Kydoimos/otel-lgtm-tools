# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""A made-up machine to run the scripts on, so that no test touches a live stack.

podman, systemctl, cosign and notify-send are stand-ins (tests/standins) that keep their state in
files and refuse a call they don't know. curl is the real one, but FakeWeb answers whatever it asks
for. quadlet, tar, sqlite3 and jq are the real ones, on files in a temporary folder. The scripts
get none of the session's own variables, so not even a real systemctl would find a live stack.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, override
from urllib.parse import unquote_plus

if TYPE_CHECKING:
    from collections.abc import Mapping

type Result = subprocess.CompletedProcess[str]
# A status and a body: a file's, read when it is asked for, or the text itself
type Page = tuple[int, str | Path]
SILENCE: Page = (0, "")  # what takes the connection, but never answers

ROOT = Path(__file__).resolve().parent.parent
STANDINS = ROOT / "tests" / "standins"
UPDATE = ROOT / "bin" / "otel-lgtm-update"
DASHBOARD = ROOT / "dashboards" / "claude-code-usage.json"
IMAGE = "docker.io/grafana/otel-lgtm"
RETENTION = "-backend-worker.compaction.block-retention"
# What the container file sets to keep metrics and traces for a year, and to let one query to Loki,
# which deletes nothing, cover as much
METRICS = "Environment=PROMETHEUS_EXTRA_ARGS=--storage.tsdb.retention.time=1y"
LOGS = "Environment=LOKI_EXTRA_ARGS=-store.max-query-length=8784h"
TRACES = f"Environment=TEMPO_EXTRA_ARGS={RETENTION}=8760h"
# Where Grafana passes a query on to one of its datasources
PROXY = "/api/datasources/proxy/uid"
RUNTIME = f"{PROXY}/prometheus/api/v1/status/runtimeinfo"

# The components of a release, unless a test names others
COMPONENTS = {
    "grafana": "13.3.2",
    "loki": "3.7.11",
    "prometheus": "3.16.0",
    "tempo": "3.1.1",
    "pyroscope": "2.5.1",
}

TEMPO_CONFIG = """\
backend_scheduler:
    provider:
        compaction:
            block_retention: 336h0m0s
backend_worker:
    compaction:
        block_retention: 8760h0m0s
"""

LOKI_CONFIG = """\
compactor:
  retention_enabled: false
limits_config:
  retention_period: 0s
table_manager:
  retention_period: 168h
"""


def keeps(time: str) -> str:
    """Return what Prometheus answers about itself when it keeps metrics for this time."""
    return json.dumps({"data": {"storageRetention": time}})


def command(
    *argv: str | Path,
    stdin: str = "",
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    timeout: float = 30,
) -> Result:
    """Run a command to its end and capture what it prints.

    A failing status is the caller's to judge, since some tests are there to see one.
    """
    return subprocess.run(  # noqa: S603 (the one call: every command is this repository's own)
        argv,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=cwd,
        timeout=timeout,
    )


class FakeWeb:
    """Grafana, the collector, Docker Hub and GitHub, all on one free local port.

    The curl stand-in sends every outside host here, its name as the first part of the path.
    `pages` has the answers by path, and `sums` those to the data queries, by a word that only
    this query has, or by the day whose spans it counts. For a day it may be a text, too: the
    error that Tempo answers then. `pages_after` and `sums_after` replace some of them once the
    stack was restarted. `refused` has a status for paths that begin with a text, until then. A
    path without an answer is a 404, and `unknown` keeps it: the `machine` fixture fails on one.

    After a restart, Tempo hides its newest 15 minutes, and counts nothing for the first `blind`
    queries: that is how many come before it has found its blocks.
    """

    def __init__(self) -> None:
        """Start serving, as a healthy stack and with nothing published."""
        self.sums: dict[str, float | str] = {
            "session_id": 12,  # sessions in Prometheus
            "[3h]": 340,  # cost samples in its last hours
            "unwrap": 3.21,  # today's cost in Loki
            "dash-db": 2,  # dashboards in Grafana
            "0 days ago": 900,  # spans in Tempo
            "5 days ago": 70,
            "300 days ago": 1200,
        }
        self.sums_after: dict[str, float | str] = {}
        self.refused: dict[str, int] = {}
        self.blind = 0
        self.restarted = Path("/nonexistent")
        features = "exemplar-storage,created-timestamp-zero-ingestion"
        self.pages: dict[str, Page] = {
            "/v1/logs": (405, ""),
            "/api/health": (200, "{}"),
            f"{PROXY}/loki/loki/api/v1/labels": (200, "{}"),
            f"{PROXY}/prometheus/api/v1/status/buildinfo": (200, "{}"),
            f"{PROXY}/prometheus/api/v1/status/flags": (
                200,
                json.dumps({"data": {"enable-feature": features}}),
            ),
            RUNTIME: (200, keeps("1y")),
            f"{PROXY}/loki/config": (200, LOKI_CONFIG),
            f"{PROXY}/tempo/ready": (200, "ready"),
            f"{PROXY}/tempo/status/config": (200, TEMPO_CONFIG),
        }
        self.pages_after: dict[str, Page] = {}
        self.asked: list[str] = []
        self.unknown: list[str] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            # One curl then asks all it has on one connection, without 40 ms between two answers
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def do_GET(self) -> None:
                status, body = fake.answer(unquote_plus(self.path))
                if (status, body) == SILENCE:
                    time.sleep(60)
                content = (body.read_text() if isinstance(body, Path) else body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            @override
            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"127.0.0.1:{self.server.server_port}"
        # shutdown() waits for the next poll, which is every half second unless told otherwise
        polling = {"poll_interval": 0.01}
        threading.Thread(target=self.server.serve_forever, kwargs=polling, daemon=True).start()

    def answer(self, url: str) -> Page:
        """Answer one request, given as its path and query."""
        self.asked.append(url)
        path, _, query = url.partition("?")
        restarted = self.restarted.exists()
        for beginning, status in self.refused.items():
            if path.startswith(beginning) and not restarted:
                return status, json.dumps({"message": "refused", "statusCode": status})
        sums = self.sums | (self.sums_after if restarted else {})
        pages = self.pages | (self.pages_after if restarted else {})
        if path in pages:
            return pages[path]
        if path == "/api/search":
            return 200, json.dumps([{}] * int(sums["dash-db"]))
        if path == f"{PROXY}/tempo/api/metrics/query":
            age = int(time.time()) - int(query.rpartition("end=")[2])
            spans = sums.get(f"{age // 86400} days ago")
            return self.spans(None if restarted and self.hides(age) else spans)
        if path.endswith("/api/v1/query"):
            value = next(value for word, value in sums.items() if word in query)
            return 200, json.dumps({"data": {"result": [{"value": [0, str(value)]}]}})
        self.unknown.append(url)
        return 404, ""

    def hides(self, age: int) -> bool:
        """Say whether a Tempo that was restarted leaves out the spans up to this age."""
        self.blind -= 1
        return self.blind >= 0 or age < 15 * 60

    def spans(self, count: float | str | None) -> Page:
        """Answer as Tempo does when it has this many spans of a day, or cannot read them."""
        if isinstance(count, str):
            return 500, f"{count}\n"
        return 200, json.dumps({"series": [{"value": count}]} if count else {}) + "\n"


class Machine:
    """A machine that runs otel-lgtm 0.43.0, with 0.44.0 published.

    What the stand-ins read and write, in the folder `fake`:

    images/NAME        an image, "/" written as "%": the release it holds
    releases/RELEASE/  what the image of a release holds. `prometheus`, `loki` and `tempo` have
                       how that program exits when it is tried, and what it says then. `digest`
                       is the image's own, `signed` the one that upstream signed; or
                       `signature-error` has what is wrong
    volumes/NAME/      a volume's data
    units/NAME         a stack's service: its container file, then its container's name
    containers/NAME    a running container: its release
    calls, refused     every call, and those that the stand-ins don't know
    registry-is-down   when a test makes it, no image can be pulled
    start-fails        when a test makes it, no unit starts
    start-is-slow      when a test makes it, that takes more than a second
    hangs              when a test makes it, a call that has this text in it takes forever:
                       systemctl before it does what it should, podman unshare after. By then
                       it has made the file `hanging`
    """

    def __init__(self, folder: Path, web: FakeWeb) -> None:
        """Set the machine up in an empty folder."""
        self.web = web
        self.home = folder / "home"
        self.fake = folder / "fake"
        self.quadlet = self.home / ".config/containers/systemd/otel-lgtm.container"
        self.backups = self.home / ".local/share/otel-lgtm-backups"
        self.data = self.fake / "volumes/lgtm-data"
        for part in ("images", "releases", "volumes", "units", "containers"):
            (self.fake / part).mkdir(parents=True)
        web.restarted = self.fake / "restarted"
        self.publish("0.43.0")
        self.publish("0.44.0", grafana="13.4.0", tempo="3.1.2")
        self.stack(self.quadlet, METRICS, LOGS, TRACES)

    def publish(self, release: str, **components: str) -> Path:
        """Publish an otel-lgtm release, and return the folder with what its image holds."""
        folder = self.fake / "releases" / release
        folder.mkdir()
        versions = {
            f"{name.upper()}_VERSION": f"v{version}"
            for name, version in (COMPONENTS | components).items()
        }
        digest = f"sha256:{hashlib.sha256(release.encode()).hexdigest()}\n"
        files = {
            "digest": digest,
            "signed": digest,
            "env": "".join(
                f"{name}={value}\n"
                for name, value in {"LGTM_VERSION": f"v{release}", **versions}.items()
            ),
            "Dockerfile": "".join(f"ARG {name}={value}\n" for name, value in versions.items()),
            **{
                f"run-{part}.sh": f'read -ra extra_args <<<"${{{part.upper()}_EXTRA_ARGS}}"\n'
                for part in ("prometheus", "loki", "tempo")
            },
            "grafana-datasources.yaml": "".join(
                f"  - name: {uid.title()}\n    uid: {uid}\n"
                for uid in ("prometheus", "loki", "tempo", "pyroscope")
            ),
            "prometheus": f"0 {keeps('1y')}\n",
            "loki": '0 level=info msg="config is valid"\n',
            "tempo": "0 tempo, version 3\n",
        }
        source = f"/raw.githubusercontent.com/grafana/docker-otel-lgtm/v{release}/docker"
        for name, text in files.items():
            (folder / name).write_text(text)
            self.web.pages[f"{source}/{name}"] = (200, folder / name)
        hub = "/hub.docker.com/v2/repositories/grafana/otel-lgtm/tags"
        self.web.pages[f"{hub}/{release}"] = (200, "{}")
        return folder

    def configure(
        self,
        *settings: str,
        file: Path | None = None,
        container: str = "otel-lgtm",
        volume: str = "lgtm-data",
    ) -> None:
        """Write a container file for release 0.43.0: these settings, and the usual ones.

        A setting given here replaces the usual ones of its kind.
        """
        usual = [
            f"Image={IMAGE}:0.43.0",
            f"ContainerName={container}",
            f"PublishPort={self.web.address}:3000",
            f"PublishPort={self.web.address}:4318",
            f"Volume={volume}:/data",
        ]
        given = {setting.partition("=")[0] for setting in settings}
        kept = [setting for setting in usual if setting.partition("=")[0] not in given]
        file = file or self.quadlet
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("\n".join(["[Container]", *kept, *settings]) + "\n")

    def stack(
        self,
        file: Path,
        *settings: str,
        unit: str = "otel-lgtm.service",
        container: str = "otel-lgtm",
        volume: str = "lgtm-data",
    ) -> None:
        """Run a stack on release 0.43.0, with some data, from a container file.

        The names are what Quadlet and podman make of the file, for the stand-ins to know.
        """
        self.configure(*settings, file=file, container=container, volume=volume)
        self.add_image(f"{IMAGE}:0.43.0", "0.43.0")
        (self.fake / "units" / unit).write_text(f"{file}\n{container}\n")
        (self.fake / "containers" / container).write_text("0.43.0\n")
        data = self.fake / "volumes" / volume
        for name in ("prometheus/wal", "loki/chunks", "tempo/blocks", "pyroscope/profiles"):
            (data / name).mkdir(parents=True)
            (data / name / "one").write_text(name)
        for name in ("grafana/data", "grafana/plugins"):
            (data / name).mkdir(parents=True)
        (data / "grafana/plugins/bundled").write_text("large")
        with closing(sqlite3.connect(data / "grafana/data/grafana.db")) as db, db:
            db.execute("create table dashboard (title)")
            db.execute("insert into dashboard values ('of 0.43.0')")

    def add_image(self, name: str, release: str) -> None:
        """Have an image in the local store."""
        (self.fake / "images" / name.replace("/", "%")).write_text(f"{release}\n")

    @property
    def images(self) -> set[str]:
        """The names of the images in the local store."""
        return {path.name.replace("%", "/") for path in (self.fake / "images").iterdir()}

    def running(self, container: str = "otel-lgtm") -> str:
        """Return the release that a container runs."""
        return (self.fake / "containers" / container).read_text().strip()

    def lines(self, name: str) -> list[str]:
        """Return the lines of one of the stand-ins' lists: `calls` or `refused`."""
        path = self.fake / name
        return path.read_text().splitlines() if path.exists() else []

    def files(self) -> dict[str, bytes]:
        """Return every file on the machine but the list of calls, to see what a run changes."""
        return {
            str(path): path.read_bytes()
            for folder in (self.home, self.fake)
            for path in folder.rglob("*")
            if path.is_file() and path.name != "calls"
        }

    @property
    def env(self) -> dict[str, str]:
        """The variables that a command gets on this machine."""
        return {
            "PATH": f"{STANDINS}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "FAKE": str(self.fake),
            "WEB": f"http://{self.web.address}",
        }

    def path_without(self, program: str) -> str:
        """Return a PATH that has all the usual programs but one."""
        folders = []
        for programs in (STANDINS, Path("/usr/bin")):
            folder = self.fake.parent / f"without {program}" / programs.name
            folder.mkdir(parents=True)
            for path in programs.iterdir():
                if path.name != program:
                    (folder / path.name).symlink_to(path)
            folders.append(str(folder))
        return ":".join(folders)

    def run(self, *argv: str | Path, stdin: str = "", **env: str) -> Result:
        """Run a command on this machine."""
        return command(*argv, stdin=stdin, env=self.env | env)

    def update(self, *args: str, stdin: str = "", **env: str) -> Result:
        """Run otel-lgtm-update."""
        return self.run(UPDATE, *args, stdin=stdin, **env)

    def interrupt(self, call: str, *args: str) -> Result:
        """Run otel-lgtm-update, and press Ctrl-C while it is in a call with this text in it."""
        (self.fake / "hangs").write_text(call)
        # Whatever a shell runs in the background ignores Ctrl-C, and so would the script here
        argv = ["/usr/bin/env", "--default-signal=INT", str(UPDATE), *args]
        with subprocess.Popen(  # noqa: S603 (as in command)
            argv,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        ) as process:
            patience = time.monotonic() + 20
            while not (self.fake / "hanging").exists() and time.monotonic() < patience:
                time.sleep(0.01)
            os.killpg(process.pid, signal.SIGINT)
            stdout, stderr = process.communicate(timeout=20)
        (self.fake / "hangs").unlink()
        (self.fake / "hanging").unlink()
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)

    def check(self, **env: str) -> Result:
        """Run otel-lgtm-update-check."""
        return self.run(ROOT / "bin/otel-lgtm-update-check", **env)

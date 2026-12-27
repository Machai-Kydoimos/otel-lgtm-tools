# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""otel-lgtm-update-check on a made-up machine: the notice it writes, and when it notifies."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from machine import COMPONENTS, IMAGE

if TYPE_CHECKING:
    from machine import Machine

GITHUB = "/api.github.com/repos"
REPOSITORIES = {
    "grafana": "grafana/grafana",
    "loki": "grafana/loki",
    "prometheus": "prometheus/prometheus",
    "tempo": "grafana/tempo",
    "pyroscope": "grafana/pyroscope",
}
# One release's tag, day in December 2026, and notes
type Release = tuple[str, int, str]


def upstream(machine: Machine, latest: str, **releases: list[Release]) -> None:
    """Set what GitHub answers: the latest otel-lgtm release, and releases of components."""
    pages = machine.web.pages
    newest = json.dumps({"tag_name": f"v{latest}"})
    pages[f"{GITHUB}/grafana/docker-otel-lgtm/releases/latest"] = (200, newest)
    for component, repository in REPOSITORIES.items():
        listed = [
            {
                "tag_name": tag,
                "published_at": f"2026-12-{day:02}T09:00:00Z",
                "body": notes,
                "draft": False,
                "prerelease": "-rc" in tag,
            }
            for tag, day, notes in releases.get(component, [])
        ]
        pages[f"{GITHUB}/{repository}/releases"] = (200, json.dumps(listed))


def notice(machine: Machine) -> list[str]:
    """Run the check, and return the notice's three fields: level, text and detail."""
    result = machine.check()
    assert result.returncode == 0, result.stderr
    path = machine.home / ".cache/otel-lgtm-updates/notice"
    return path.read_text().removesuffix("\n").split("|")


def test_nothing_new(machine: Machine) -> None:
    """With nothing to report the texts are empty, and nobody is notified."""
    upstream(machine, "0.43.0", loki=[("v3.7.11", 1, "Fixes CVE-2026-0001")])
    assert notice(machine) == ["ok", "", ""]
    assert not [call for call in machine.lines("calls") if call.startswith("notify-send")]


def test_newer_release(machine: Machine) -> None:
    """A release without known fixes is an update, no more."""
    upstream(machine, "0.44.0", grafana=[("v13.4.0", 8, "### Features\n- Faster")])
    text = "otel-lgtm 0.44.0 is out (you run 0.43.0)"
    assert notice(machine) == ["update", "lgtm 0.44.0 available", text]


def test_release_with_fixes(machine: Machine) -> None:
    """The fixes it bundles are counted once each, and per component."""
    upstream(
        machine,
        "0.44.0",
        grafana=[
            ("v13.4.0", 8, "- Fix CVE-2026-0001\n- Fix CVE-2026-0002"),
            ("v13.3.3", 8, "- Fix CVE-2026-0001"),
        ],
        tempo=[("v3.1.2", 9, "Update Go (CVE-2026-0002)")],
    )
    level, text, detail = notice(machine)
    assert (level, text) == ("security", "lgtm 0.44.0 fixes 2 CVEs")
    fixes = "grafana 13.4.0 (2 CVEs), tempo 3.1.2 (1 CVE)"
    assert detail == f"otel-lgtm 0.44.0 (you run 0.43.0) fixes: {fixes}"


def test_fix_that_no_release_has_yet(machine: Machine) -> None:
    """A fix in a component alone is pending: there is nothing to update to."""
    upstream(machine, "0.43.0", grafana=[("v13.3.4", 22, "- Fix CVE-2026-0003")])
    detail = "not in any otel-lgtm release yet: grafana 13.3.4 (1 CVE)"
    assert notice(machine) == ["pending", "1 CVE pending (grafana)", detail]


def test_fixes_both_bundled_and_pending(machine: Machine) -> None:
    """The text keeps to what can be done now, and the detail names the rest."""
    upstream(
        machine,
        "0.44.0",
        grafana=[("v13.4.0", 8, "CVE-2026-0001"), ("v13.4.1", 22, "CVE-2026-0003")],
    )
    level, text, detail = notice(machine)
    assert (level, text) == ("security", "lgtm 0.44.0 fixes 1 CVE")
    assert detail.endswith("; not in any otel-lgtm release yet: grafana 13.4.1 (1 CVE)")


def test_same_id_in_another_component(machine: Machine) -> None:
    """Loki's fix for a shared module does nothing for a Tempo that lacks it."""
    machine.publish("0.45.0", loki="3.7.12")
    upstream(
        machine,
        "0.45.0",
        loki=[("v3.7.12", 9, "CVE-2026-0004")],
        tempo=[("v3.1.3", 9, "CVE-2026-0004")],
    )
    level, _, detail = notice(machine)
    assert level == "security"
    assert "fixes: loki 3.7.12 (1 CVE); not in any otel-lgtm release yet: tempo 3.1.3" in detail


def test_fix_on_an_older_line(machine: Machine) -> None:
    """One published later than the bundled release is not in it, though its number is lower."""
    upstream(
        machine,
        "0.44.0",
        grafana=[("v13.4.0", 8, "- Faster"), ("v13.3.9", 22, "- Fix CVE-2026-0005")],
    )
    assert notice(machine)[0] == "pending"


@pytest.mark.parametrize(
    "notes",
    [
        "- [SECURITY] Bump a module",
        "* **security/HIGH/:** Update a module [SECURITY]",
        "- [security] Bump a module",
        "## 🔒 Security 🔒\n- Bump a module",
        "- patch(security): apply patches",
        "* Security updates for the UI",
        "* Bump security deps",
        "* Update a module (GHSA-xxxx-xxxx-xxxx)",
        "* **security:** Bump Go to 1.27.4",
        "* **deps/security:** Update Go to 1.27.5",
        "* fix(security): update golang.org/x/net to v0.62.0",
        "- `deps`: Build with Go 1.27.4 to pick up upstream security and bug fixes.",
        "Maintenance release to update Go version and address security vulnerability.",
        "- Switch the base image from Debian to Ubuntu to fix critical security issues",
    ],
)
def test_fixes_without_an_id(machine: Machine, notes: str) -> None:
    """Each project marks fixes its own way, often without a CVE id."""
    upstream(machine, "0.43.0", tempo=[("v3.1.2", 9, notes)])
    assert notice(machine)[:2] == ["pending", "CVE fixes pending (tempo)"]


@pytest.mark.parametrize(
    "notes",
    [
        "- Improved security of the login page",
        "- Faster queries",
        "- Remove busybox from the image, to prevent future vulnerabilities",
    ],
)
def test_ordinary_notes(machine: Machine, notes: str) -> None:
    """The word alone does not make a fix."""
    upstream(machine, "0.43.0", tempo=[("v3.1.2", 9, notes)])
    assert notice(machine)[0] == "ok"


def test_named_and_unnamed_fixes(machine: Machine) -> None:
    """A plus says that there are more fixes than ids."""
    upstream(
        machine,
        "0.43.0",
        loki=[("v3.7.12", 9, "CVE-2026-0006"), ("v3.7.13", 16, "[SECURITY] Bump Go")],
    )
    assert notice(machine)[1] == "1+ CVEs pending (loki)"


def test_emergency_and_preview_releases(machine: Machine) -> None:
    """Some of Grafana's fixes come out only as +security; a preview is no release."""
    upstream(
        machine,
        "0.43.0",
        grafana=[("v13.3.2+security-01", 12, "CVE-2026-0007")],
        loki=[("v4.0.0-rc.1", 12, "CVE-2026-0008")],
    )
    assert notice(machine)[1] == "1 CVE pending (grafana)"


def test_release_without_an_image(machine: Machine) -> None:
    """Until Docker Hub has it, a release cannot be installed, so it is not reported."""
    hub = "/hub.docker.com/v2/repositories/grafana/otel-lgtm/tags"
    machine.web.pages[f"{hub}/0.44.0"] = (404, "")
    upstream(machine, "0.44.0")
    assert notice(machine)[0] == "ok"


@pytest.mark.parametrize("path", ["hub.docker.com", "api.github.com/repos/grafana/loki"])
def test_failed_check_keeps_the_old_notice(machine: Machine, path: str) -> None:
    """An outage must not read as "all clear", so the notice keeps its age."""
    upstream(machine, "0.44.0")
    assert notice(machine)[0] == "update"
    file = machine.home / ".cache/otel-lgtm-updates/notice"
    before = (file.read_text(), file.stat().st_mtime_ns)
    for url in machine.web.pages:
        if url.startswith(f"/{path}"):
            machine.web.pages[url] = (503, "")
    assert machine.check().returncode != 0
    assert (file.read_text(), file.stat().st_mtime_ns) == before


def test_one_notification_per_finding(machine: Machine) -> None:
    """The same finding notifies once; a new one beside it notifies again."""
    fix = ("v13.3.4", 22, "CVE-2026-0003")
    counts = []
    for loki in ([], [], [("v3.7.12", 23, "CVE-2026-0009")]):
        upstream(machine, "0.43.0", grafana=[fix], loki=loki)
        notice(machine)
        calls = machine.lines("calls")
        counts.append(sum(call.startswith("notify-send") for call in calls))
    assert counts == [1, 1, 2]


def test_pin_that_is_no_release_number(machine: Machine) -> None:
    """With `latest` pinned, the image says which release it is."""
    machine.add_image(f"{IMAGE}:latest", "0.43.0")
    machine.configure(f"Image={IMAGE}:latest")
    upstream(machine, "0.44.0")
    assert "you run 0.43.0" in notice(machine)[2]


def test_every_component_is_asked_about(machine: Machine) -> None:
    """The made-up releases and the script agree on what a release bundles."""
    upstream(machine, "0.43.0")
    notice(machine)
    asked = {url.partition("?")[0] for url in machine.web.asked if "per_page" in url}
    assert asked == {f"{GITHUB}/{REPOSITORIES[name]}/releases" for name in COMPONENTS}


@pytest.mark.parametrize("option", ["-h", "--help"])
def test_help_is_the_header(machine: Machine, option: str) -> None:
    """It prints the script's own description, up to its last line, and checks nothing."""
    upstream(machine, "0.44.0")
    result = machine.check(option)
    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout.startswith("otel-lgtm-update-check — is a newer")
    assert result.stdout.endswith("(748 assets each) for nothing.\n")
    assert not machine.web.asked


@pytest.mark.parametrize("argument", ["--now", "0.44.0"])
def test_wrong_arguments(machine: Machine, argument: str) -> None:
    """What it doesn't know it refuses, instead of ignoring it, and it checks nothing."""
    upstream(machine, "0.44.0")
    result = machine.check(argument)
    assert (result.returncode, result.stdout) == (2, "")
    assert result.stderr.startswith("usage: otel-lgtm-update-check")
    assert not machine.web.asked

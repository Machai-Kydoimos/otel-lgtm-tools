# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""What the repository holds: a dashboard that shows everything, and nothing private."""

from __future__ import annotations

import json
import re

import pytest

from machine import DASHBOARD, ROOT, command

# What must not be published: see CLAUDE.md. A pattern does not match itself here.
PRIVATE = {
    "an email address": r"[\w.+-]+@(?!users\.noreply\.github\.com)[\w-]+\.[a-z]{2,}",
    "a home folder": r"/(home|Users)/[a-z]\w*",
    "a user's runtime folder": r"/run/user/\d+",
    "a session id": r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    "a token": r"\b(gh[pousr]_|github_pat_|glsa_|sk-ant-)\w{16,}",
}


def test_nothing_private() -> None:
    """No file that git knows or would add holds personal data."""
    listed = command("git", "ls-files", "--cached", "--others", "--exclude-standard", cwd=ROOT)
    paths = [ROOT / name for name in listed.stdout.splitlines()]
    assert ROOT / "README.md" in paths
    found = [
        f"{path.relative_to(ROOT)}:{number}: {what}"
        for path in paths
        if path.is_file()
        # The picture is no text, but can carry some
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1)
        for what, pattern in PRIVATE.items()
        if re.search(pattern, line)
    ]
    assert not found


def test_dashboard_imports_anywhere() -> None:
    """It has no database id, and asks only for datasources that the image provides."""
    text = DASHBOARD.read_text()
    dashboard = json.loads(text)
    assert dashboard["id"] is None
    assert dashboard["uid"] == "claude-code-usage"
    uids = set(re.findall(r'"uid": "([^"]*)"', text))
    built_in = "-- Grafana --"  # every Grafana has it, for annotations
    assert uids == {"claude-code-usage", "loki", "prometheus", built_in}


PANELS = json.loads(DASHBOARD.read_text())["panels"]
TILES = {panel["title"]: panel for panel in PANELS if panel["type"] == "stat"}
CHARTS = {panel["title"]: panel for panel in PANELS if panel["type"] == "timeseries"}


@pytest.mark.parametrize("title", TILES)
def test_tile_is_about_now(title: str) -> None:
    """Over a range it would show the last point of that, which over a year is up to a day old."""
    now = {"loki": {"queryType": "instant"}, "prometheus": {"instant": True, "range": False}}
    tile = TILES[title]
    for target in tile["targets"]:
        assert target | now[tile["datasource"]["type"]] == target


def test_tiles_are_red_only_for_what_is_bad() -> None:
    """By default Grafana has them red from 80 on: a good share of the cache, or 80 seconds."""
    colors = {
        title: [step["color"] for step in tile["fieldConfig"]["defaults"]["thresholds"]["steps"]]
        for title, tile in TILES.items()
    }
    assert colors["Cache read share (24h)"] == ["red", "yellow", "green"]
    assert colors["Active time (24h)"] == ["green"]


@pytest.mark.parametrize("title", CHARTS)
def test_chart_leaves_no_time_out(title: str) -> None:
    """Each point is about all the time until the next. A fixed hour would skip most of a year."""
    chart = CHARTS[title]
    step = {"loki": "$__auto", "prometheus": "$__interval"}[chart["datasource"]["type"]]
    for target in chart["targets"]:
        assert re.findall(r"\[(.*?)\]", target["expr"]) == [step]


BARS = [title for title, it in CHARTS.items() if "bars" in json.dumps(it["fieldConfig"])]


@pytest.mark.parametrize("title", BARS)
def test_bar_stands_on_its_time(title: str) -> None:
    """It begins at its point, and so adds up what came after that; and all of it is visible."""
    chart = CHARTS[title]
    look = chart["fieldConfig"]["defaults"]
    assert (look["custom"]["barAlignment"], look["min"]) == (1, 0)
    assert look["custom"]["stacking"]["mode"] == "normal"
    # Loki's "offset" takes no days, and Grafana writes a step of 24 hours as 1d
    step = {"loki": "${__interval_ms}ms", "prometheus": "$__interval"}[chart["datasource"]["type"]]
    for target in chart["targets"]:
        assert f"] offset -{step})" in target["expr"]

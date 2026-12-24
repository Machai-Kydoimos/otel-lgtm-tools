# Copyright (c) 2026 Richard Graham. MIT License: see LICENSE.
"""What the repository holds: a dashboard that imports anywhere, and nothing private."""

from __future__ import annotations

import json
import re

from machine import ROOT, command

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
        for number, line in enumerate(path.read_text().splitlines(), 1)
        for what, pattern in PRIVATE.items()
        if re.search(pattern, line)
    ]
    assert not found


def test_dashboard_imports_anywhere() -> None:
    """It has no database id, and asks only for datasources that the image provides."""
    text = (ROOT / "dashboards/claude-code-usage.json").read_text()
    dashboard = json.loads(text)
    assert dashboard["id"] is None
    assert dashboard["uid"] == "claude-code-usage"
    uids = set(re.findall(r'"uid": "([^"]*)"', text))
    built_in = "-- Grafana --"  # every Grafana has it, for annotations
    assert uids == {"claude-code-usage", "loki", "prometheus", built_in}

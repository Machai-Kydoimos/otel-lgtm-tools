# otel-lgtm-tools

Two Bash scripts and a Grafana dashboard that look after a local telemetry stack for Claude Code:
the `grafana/otel-lgtm` image under rootless Podman, Quadlet and systemd user units.

Read [docs/todo.md](docs/todo.md) first: the open questions for the owner, and the work to do. Then
[docs/notes.md](docs/notes.md): what is known about the stack, and how it was checked.

## The live stack

This checkout is on the machine that runs the owner's own stack. It holds real data, and other
Claude Code sessions keep sending to it.

- Ask the owner before you run `otel-lgtm-update` without `--dry-run`, restart `otel-lgtm.service`,
  or change anything in `~/.local/bin`, `~/.config/containers/systemd`, the `lgtm-data` volume, the
  otel-lgtm images or `~/.local/share/otel-lgtm-backups`.
- Until problem 1 in docs/todo.md is fixed, nobody should run it without `--dry-run` for the release
  that is already pinned: that deletes the way back to the previous one.
- What runs is the copy in `~/.local/bin`, not `bin/`. On 2026-12-22 the two were identical.
- Test changes on a throwaway stack with its own names, ports and volume, as in
  docs/tests-as-run.md.

## This repository is going to be public

The owner chose a public repository under Machai-Kydoimos on GitHub, with the MIT license.

- Keep out of files, commits, issues and pull requests: usage figures, costs, session ids, prompts,
  email addresses, home folder paths, and anything from a backup.
- On the live stack the scripts print session counts and costs, so don't paste that output.
- Notes that must stay private go in `CLAUDE.local.md`, which git ignores and Claude Code loads.

## Working here

- There is no remote yet: ask before you create it or push.
- Don't merge a pull request unless the owner asks for it.
- Ask before you rely on anything that the owner would have to install, and say why it helps.
- US English; dates as 2026-12-22; 24-hour times.

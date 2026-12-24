# otel-lgtm-tools

Two Bash scripts and a Grafana dashboard that look after a local telemetry stack for Claude Code:
the `grafana/otel-lgtm` image under rootless Podman, Quadlet and systemd user units.

Read [docs/todo.md](docs/todo.md) first: the open questions for the owner, and the work to do. Then
[docs/notes.md](docs/notes.md): what is known about the stack, and how it was checked.

## The live stack

The scripts act on the stack of the machine they run on, if it has one:
`systemctl --user status otel-lgtm.service` tells. It holds its owner's real data, and their
Claude Code sessions keep sending to it, probably this one too.

- Ask before you run `otel-lgtm-update` without `--dry-run`, stop or restart `otel-lgtm.service`, or
  change anything in `~/.local/bin`, `~/.config/containers/systemd`, the `lgtm-data` volume, the
  otel-lgtm images or `~/.local/share/otel-lgtm-backups`.
- Until problem 1 in docs/todo.md is fixed, nobody should run it without `--dry-run` for the release
  that is already pinned: that deletes the way back to the previous one.
- What runs is the copy in `~/.local/bin`, not `bin/`. This prints nothing when the two are the same:
  `for f in bin/*; do cmp "$f" ~/.local/"$f"; done`
- The tests run the scripts on a made-up machine, so they never touch the stack. What they can't
  show needs a throwaway stack with its own names, ports and volume, as in docs/tests-as-run.md.

## This repository is going to be public

The owner chose a public repository under Machai-Kydoimos on GitHub, with the MIT license.

- Keep out of files, commits, issues and pull requests: usage figures, costs, session ids, prompts,
  email addresses, home folder paths, and anything from a backup.
- On the live stack the scripts print session counts and costs, so don't paste that output.
- Notes that must stay private go in `CLAUDE.local.md`, which git ignores and Claude Code loads.

## Working here

- Say what you want to change and wait for the OK before you edit anything, this file included.
- Work on a branch, one for each step, and show the diff before it goes to `main`.
- Every fix comes with a test that fails without it. `uv run pytest` runs the tests and the
  linters, and has to pass before you call anything done.
- claude-statusline reads the notice that `otel-lgtm-update-check` writes, so a new format has to
  change in both places. The script's header describes it.
- Ask before you create the GitHub repository or push. Merge a pull request only when the owner
  asks for it.
- Ask before you rely on anything that would have to be installed, and say why it helps.
- US English; dates as 2026-12-22; 24-hour times.

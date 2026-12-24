# otel-lgtm-tools

Tools for running [`grafana/otel-lgtm`](https://github.com/grafana/docker-otel-lgtm) as a lasting,
local telemetry stack for [Claude Code](https://code.claude.com/docs/en/monitoring-usage), with
rootless Podman, Quadlet and systemd:

- `bin/otel-lgtm-update` moves the stack to another release: it checks the new image, backs up the
  data, restarts, and verifies that nothing was lost. `--rollback` goes back to the release before
  that. `--help` explains each step; `--dry-run` changes nothing.
- `bin/otel-lgtm-update-check` looks for newer releases and for security fixes in the bundled
  components, and writes a notice that
  [claude-statusline](https://github.com/Machai-Kydoimos/claude-statusline) shows.
- `dashboards/claude-code-usage.json` is a Grafana dashboard of Claude Code's cost, tokens and
  sessions.

`tools/install.sh` copies the two scripts to `~/.local/bin`, and keeps the copies that it replaces.
With `-n` it only shows what would change.

They were written for one machine's setup, which [docs/notes.md](docs/notes.md) describes. The known
problems are in [docs/todo.md](docs/todo.md): read them before you use the update script.

An unofficial project, not affiliated with Grafana Labs or Anthropic. [MIT license](LICENSE).

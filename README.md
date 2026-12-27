# otel-lgtm-tools

[![CI][ci-badge]][ci]
[![License][license-badge]](LICENSE)

[![ShellCheck: checked][shellcheck-badge]][linters]
[![Ruff][ruff-badge]][linters]
[![mypy: checked][mypy-badge]][linters]
[![rumdl: checked][rumdl-badge]][linters]
[![actionlint: checked][actionlint-badge]][linters]
[![zizmor][zizmor-badge]][linters]

Claude Code can [export its telemetry](https://code.claude.com/docs/en/monitoring-usage): what each
request cost, its tokens, the sessions, and traces of what it did. The
[`grafana/otel-lgtm`](https://github.com/grafana/docker-otel-lgtm) image has everything in one
container to store that and look at it. These tools look after such a stack on your own machine, with
rootless Podman, Quadlet and systemd:

- **`otel-lgtm-update`** moves the stack to another release: it backs up the data, checks that
  nothing was lost, and can go back to the release before.
- **`otel-lgtm-update-check`** looks every day for a newer release, and for security fixes in the
  programs that the image bundles.
- **A Grafana dashboard** shows Claude Code's cost by model, effort and source, its tokens, sessions
  and lines of code, over an hour or a year.
- **[An example](examples/otel-lgtm.container)** of the container file keeps metrics and traces for a
  year, where the image's own settings delete them after two weeks.

An unofficial project, not affiliated with Grafana Labs or Anthropic.

![The dashboard over 30 days: four figures for the last day at the top, and below them bars for the
cost by model, tokens by type, cost by effort and by source, sessions, lines of code and edit
decisions, and lines for the token rate](docs/dashboard.png)

*Made-up data, on a throwaway stack.*

**[Set it up](#set-it-up)** · [Update the stack](#update-the-stack) ·
[The daily check](#the-daily-check) · [The dashboard](#the-dashboard) · [Your data](#your-data) ·
[Your own container file](#your-own-container-file)

## Set it up

If you have such a stack already, see [what the tools expect of it](#your-own-container-file), and
go on with [the tools](#install-the-tools).

### Requirements

- Linux with systemd, and Podman with Quadlet. Everything runs as your own user, without root. The
  tools are developed on Fedora 43 (Podman 5.8), and CI tests them on Ubuntu 26.04 (Podman 5.7) and
  Debian 13 (Podman 5.4).
- Bash 5.2 or later, curl, jq and SQLite's `sqlite3`.
- About 6 GB of disk for the image, since the release before the present one is kept too, and 1 GB
  of memory.
- Optional: [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) 3 or later, to
  check the signature of each new image, and `notify-send`, for desktop notifications.

### Start the stack

```shell
git clone https://github.com/Machai-Kydoimos/otel-lgtm-tools.git
cd otel-lgtm-tools && mkdir -p ~/.config/containers/systemd
cp examples/otel-lgtm.container ~/.config/containers/systemd/
podman pull docker.io/grafana/otel-lgtm:0.44.0
systemctl --user daemon-reload
systemctl --user start otel-lgtm.service
```

After about 10 seconds, Grafana answers on <http://127.0.0.1:3000>. From now on the stack starts when
you log in. To have it run from boot on, whether you are logged in or not, use
`loginctl enable-linger`.

[The file](examples/otel-lgtm.container) says what each of its settings is for. Look it over before
the first start: how long to keep the data is easier to decide now, because Prometheus and Tempo
delete for good what is older.

### Point Claude Code at it

Add this to `~/.claude/settings.json`. New sessions read it when they start:

```json
{
  "env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4317",
    "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE": "cumulative"
  }
}
```

Don't leave out the last line. Without it, Claude Code sends what was added since the last time
instead of running totals. The stack accepts that, but Prometheus drops it, and nothing says so.

For traces, which are in beta, add `"CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1"` and
`"OTEL_TRACES_EXPORTER": "otlp"`. The dashboard needs none.

### Install the tools

```shell
tools/install.sh
mkdir -p ~/.config/systemd/user
cp examples/otel-lgtm-update-check.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now otel-lgtm-update-check.timer
```

The installer copies the two scripts to `~/.local/bin`, and keeps each copy that it replaces as
`<name>.bak-<date>`. With `-n` it only shows what would change.

### Import the dashboard

Open <http://127.0.0.1:3000/dashboard/import> and upload
[`dashboards/claude-code-usage.json`](dashboards/claude-code-usage.json). Or import it from here,
which also replaces an older version of it:

```shell
jq '{dashboard: ., overwrite: true}' dashboards/claude-code-usage.json |
  curl -fsS --json @- http://127.0.0.1:3000/api/dashboards/db
```

## Update the stack

```shell
otel-lgtm-update --dry-run 0.45.0   # what it would do; it changes nothing
otel-lgtm-update 0.45.0
otel-lgtm-update --rollback         # back to the release before the last update
```

An update takes a minute or two, plus the download. It first checks that all of the stack answers, and
asks whether to go on, unless you gave it `--yes`. Then:

1. It pulls the new image while the stack keeps running, and has cosign check that upstream signed
   it.
2. It tries your settings on the new programs. One that refuses its settings would take the whole
   stack down, and a Prometheus that ignores how long to keep metrics would delete the older ones as
   soon as it starts.
3. It backs up the data of Grafana, Prometheus, Loki and Tempo.
4. It keeps the present image for a rollback, and writes the new release into the container file.
5. It restarts the stack. For 6 to 7 seconds, Claude Code has nowhere to send its telemetry, so what
   it sends then may be lost. The traces of up to half a minute before are lost as well.
6. It compares the data and the dashboards with what was there before.
7. It deletes the images and backups that a rollback no longer needs: all but the last two releases,
   and all but the newest three backups.

When a step fails, it says what is wrong, whether the stack was changed, and how to go back. It never
goes back by itself.

A rollback puts Grafana's database of just before the update back, because Grafana can't run on one
that a newer Grafana has changed. Dashboards that you changed since then are set aside, not deleted.
Metrics, logs and traces all stay. It goes back one release, not further.

`otel-lgtm-update --help` explains each step in detail.

Every Saturday, [a workflow][rehearsal] rehearses the update to the newest release, and the way back,
on throwaway stacks with the example's settings. So it shows whether a new release works with these
tools before you update to it.

## The daily check

`otel-lgtm-update-check` compares the release in your container file with the newest one, and the
programs in it with their own releases. What it finds is one of these:

| Level | Means |
| --- | --- |
| `security` | The newest release has security fixes that yours lacks. Update. |
| `pending` | A bundled program has a security fix that no release of the image has yet. Wait. |
| `update` | There is a newer release, without a known security fix. |
| `ok` | There is nothing to report. |

Each finding is sent as a desktop notification once. The present state is in
`~/.cache/otel-lgtm-updates/notice`, as one line `<level>|<short text>|<detail>`, and
[claude-statusline](https://github.com/Machai-Kydoimos/claude-statusline) shows it on Claude Code's
status line. The file is written only when a check has worked, so an old one means that the check has
stopped. To check now:

```shell
systemctl --user start otel-lgtm-update-check.service
cat ~/.cache/otel-lgtm-updates/notice
```

It recognizes a security fix by what the release notes say, so it misses one whose notes don't
mention it. The OpenTelemetry Collector is not checked at all, because its notes don't name them.
`otel-lgtm-update-check --help` explains that in detail.

## The dashboard

- **Costs** are Claude Code's own estimates for each request, at API prices. On a Pro or Max plan
  they are a measure of use, not a charge.
- **Each bar adds up all the time until the next one**, so nothing is left out: one per hour for a
  day, one per 3 hours for a week, one per 12 hours for a month, and one per day for a year.
- **Costs and tokens add up exactly**, because they come from the log of each request, in Loki.
  Sessions, lines of code, edit decisions and active time come from Prometheus, whose sums can be off
  by a few percent.

## Your data

- **What it is.** Claude Code's telemetry names your email address, your account and each session.
  Prompts, commands and the contents of files are left out unless you [switch them
  on](https://code.claude.com/docs/en/monitoring-usage#common-configuration-variables).
- **Where it is.** In the Podman volume `lgtm-data`, and the newest three backups of it in
  `~/.local/share/otel-lgtm-backups`.
- **Who can see it.** Everyone who can reach Grafana's port, which has no login. The example opens it
  on 127.0.0.1 only, so that is every user and program on your machine, and nobody else.
- **What leaves the machine.** None of it. But Grafana, Loki, Tempo and Pyroscope send anonymous
  usage reports to Grafana Labs by default; [SECURITY.md](SECURITY.md#the-stack) says how to stop
  them.

How long it stays depends on the settings:

| Data | With the image's own settings | With those of the example |
| --- | --- | --- |
| Metrics, in Prometheus | 15 days | a year |
| Traces, in Tempo | 14 days | a year |
| Logs, in Loki | for good | for good |

Upstream means the image for development, demos and tests, not for production. For the telemetry of
your own Claude Code sessions that is enough, but all of it is in one place: copy the backups to
another disk if you would miss it.

## Your own container file

The tools read the names of the unit, the container and the volume, and the ports, from what Quadlet
makes of your container file. They expect:

- rootless Podman, and the file at `~/.config/containers/systemd/otel-lgtm.container`, or where
  `OTEL_LGTM_QUADLET` says;
- one line `Image=docker.io/grafana/otel-lgtm:<release>` in it;
- a named volume on `/data`, and published ports for 3000 (Grafana) and 4318 (OTLP over HTTP);
- Grafana without a login, which is the image's default.

These variables change what they do. The daily check gets them from `Environment=` lines in its
service:

| Variable | For |
| --- | --- |
| `OTEL_LGTM_QUADLET` | another container file |
| `OTEL_LGTM_BACKUPS` | another folder for the backups |
| `OTEL_LGTM_KEEP_BACKUPS` | the number of backups to keep, 3 by default |
| `GITHUB_TOKEN` | the daily check's requests to GitHub, should 60 an hour not be enough; it makes 6 |

## Updating and removing the tools

In your clone, `git pull && tools/install.sh` updates the scripts. For a newer dashboard, import the
file again. There are no releases yet: `main` is what CI tests on every change.

To remove the tools, stop the timer and delete what you copied:

```shell
systemctl --user disable --now otel-lgtm-update-check.timer
rm ~/.config/systemd/user/otel-lgtm-update-check.*
rm ~/.local/bin/otel-lgtm-update*
rm -r ~/.cache/otel-lgtm-updates
```

The stack does not need them, and goes on without them. To remove that too, stop
`otel-lgtm.service`, and delete its container file, the volume `lgtm-data` and the backups. That
deletes all of your telemetry.

## Contributing

Found a mistake, or something missing? [Open an
issue](https://github.com/Machai-Kydoimos/otel-lgtm-tools/issues). What the tools print has your
costs, session counts and folder names in it, so take out what is private first.

[CONTRIBUTING.md](CONTRIBUTING.md) covers the tests, the rehearsal on real stacks, and the linters.
[docs/notes.md](docs/notes.md) is what is known about the stack, and how that was checked.

## License

[MIT](LICENSE).

<!-- rumdl has no badge of its own, so this one carries its small-size mark, favicon.svg from
     its repository, as data in the URL. -->

[actionlint-badge]: https://img.shields.io/badge/actionlint-checked-2088FF?logo=githubactions&logoColor=white
[ci]: https://github.com/Machai-Kydoimos/otel-lgtm-tools/actions/workflows/ci.yml?query=branch%3Amain
[ci-badge]: https://github.com/Machai-Kydoimos/otel-lgtm-tools/actions/workflows/ci.yml/badge.svg?branch=main
[license-badge]: https://img.shields.io/github/license/Machai-Kydoimos/otel-lgtm-tools
[linters]: CONTRIBUTING.md#linters
[mypy-badge]: https://www.mypy-lang.org/static/mypy_badge.svg
[rehearsal]: https://github.com/Machai-Kydoimos/otel-lgtm-tools/actions/workflows/rehearsal.yml
[ruff-badge]: https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json
[rumdl-badge]: https://img.shields.io/badge/rumdl-checked-2A6DB2?logo=data:image/svg%2Bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCA2NCA2NCI%2BPGcgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjRjA0QjUwIiBzdHJva2Utd2lkdGg9IjEwIiBzdHJva2UtbGluZWNhcD0icm91bmQiIHN0cm9rZS1saW5lam9pbj0icm91bmQiPjxwYXRoIGQ9Ik0yNyA4IDE1IDU2Ii8%2BPHBhdGggZD0iTTQ4IDggMzYgNTYiLz48cGF0aCBkPSJNMTAgMjVoNDQiLz48cGF0aCBkPSJNNyA0M2g0NCIvPjwvZz48L3N2Zz4%3D
[shellcheck-badge]: https://img.shields.io/badge/ShellCheck-checked-4EAA25?logo=gnubash&logoColor=white
[zizmor-badge]: https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white

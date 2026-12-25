# Security

How to report a vulnerability, which versions get fixes, what to know about the stack, and what the
tools run, read, write and send.

## Reporting

Use GitHub's **private vulnerability reporting**: the *Report a vulnerability* button on this
repository's
[Security tab](https://github.com/Machai-Kydoimos/otel-lgtm-tools/security/advisories/new). Do not
open a public issue for anything with a security dimension. What concerns the image, or a program in
it, belongs [upstream](https://github.com/grafana/docker-otel-lgtm).

## Supported versions

Fixes go to `main`. There are no releases yet, so report against the newest commit.
`tools/install.sh -n` shows how your installed copies differ from your clone.

## The stack

- **Its Grafana has no login.** Whoever reaches it is an admin, who can read all of the telemetry and
  change or delete dashboards. So publish its ports on 127.0.0.1 only, as
  [the example](examples/otel-lgtm.container) does. Every user and program on the machine still
  reaches them.
- **The telemetry is personal.** It names your email address, your account and your sessions, and
  holds prompts, commands and file contents if you have Claude Code send those.
- **So are the backups.** They hold all of that, unencrypted. They are ordinary files in your home
  folder, and other users can read them if that folder lets them in.
- **Four of its programs report to Grafana Labs.** Grafana, Loki, Tempo and Pyroscope send anonymous
  usage reports by default, and Grafana looks for updates.

Those reports are about the programs, not about your telemetry. To stop them, add
`-reporting.enabled=false` to the `LOKI_EXTRA_ARGS` and `TEMPO_EXTRA_ARGS` of the container file, and
these lines to its `[Container]` section (tested with 0.44.0):

```ini
Environment=GF_ANALYTICS_REPORTING_ENABLED=false
Environment=GF_ANALYTICS_CHECK_FOR_UPDATES=false
Environment=GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES=false
Environment=PYROSCOPE_EXTRA_ARGS=-usage-stats.enabled=false
```

## The tools

Nothing runs as root. The scripts use `podman` and `systemctl --user` as you, and `podman unshare` to
read and restore what is in the volume.

- **`otel-lgtm-update` downloads and runs new code**: the release that you name, from Docker Hub.
  With cosign installed, it first checks that upstream's release workflow signed that image, and
  stops if that can't be confirmed. Without cosign, it says that the signature was not checked. Then
  it tries your settings on the new programs, in containers without a network and without your data.
- **What it deletes**: images of older otel-lgtm releases, and its own older backups. It lists them
  first in a dry run. It never deletes the volume or your data in it: a rollback sets Grafana's
  present data aside, and says how to delete it.
- **`otel-lgtm-update-check` runs unattended, every day.** It reads the container file, and asks
  GitHub and Docker Hub for public release data. It counts the vulnerabilities that release notes
  name. None of their text gets into the notice or the desktop notification.
- **`tools/install.sh`** writes the scripts to `~/.local/bin`, and keeps the copies that it replaces.

All that the scripts reach outside of your machine:

| Host | For |
| --- | --- |
| `hub.docker.com` and Docker Hub's registry | whether a release's image is there, and the image |
| `api.github.com` | the releases of otel-lgtm and of the programs in it |
| `raw.githubusercontent.com` | the files of a release whose image is not on your machine |
| Sigstore, by way of cosign | the keys and records that an image's signature is checked against |

These requests are for public data, and have nothing about you or your telemetry in them. If
`GITHUB_TOKEN` is set, it goes to `api.github.com` alone, with the daily check's requests.

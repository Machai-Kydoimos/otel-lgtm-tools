# Contributing

This file is for changing the scripts and the dashboard: how to try a change, the tests, the linters
and CI. The [README](README.md) is for using them. [docs/notes.md](docs/notes.md) is what is known
about the stack and how each point was checked, and [docs/todo.md](docs/todo.md) what is still open.

## Trying a change

What runs are the copies in `~/.local/bin`, so a change in `bin/` does nothing until it is installed:

```shell
tools/install.sh -n   # what would change, as a diff for each file
tools/install.sh
```

The installer takes only committed versions, unless you add `-f`, and names the commit. It renames
each new copy into place instead of overwriting the old one, because Bash reads a script while it
runs it.

`bin/otel-lgtm-update --dry-run VERSION` tries a working copy on your stack without changing it. Like
everything the scripts print about a live stack, that has costs and session counts in it: keep it out
of commits, issues and pull requests.

## Tests

```shell
uv run pytest                # the tests and linters, in about a minute
uv run pytest -m rehearsal   # updates and rollbacks of real stacks, in 3 to 4 minutes
```

[uv](https://docs.astral.sh/uv/) gets pytest and the linters, at the versions that `uv.lock` pins. The
rest is the system's own: Podman with its quadlet, `systemd-analyze`, curl, jq and `sqlite3`.

Every fix comes with a test that fails without it.

**The tests** run the scripts on a made-up machine, which `tests/machine.py` sets up for each: a home
folder, a container file with the settings of
[`examples/otel-lgtm.container`](examples/otel-lgtm.container), a volume with some data, and a web
server in place of Grafana, GitHub and Docker Hub. `podman`, `systemctl` and a few more are stand-ins,
which refuse a call that they don't know (`tests/standins`). So no test touches a live stack.

**The rehearsal** starts real stacks, with names, ports and volumes of their own. Made-up sessions
keep sending telemetry to them while the updater moves them from the second newest release on your
machine to the newest, and back. It also asks the new release all of the dashboard's queries. The
scripts reach the real `podman`, `systemctl` and `curl` through `tests/guards` there, which refuse
whatever does not belong to the throwaway stack. It needs two releases of the image, 2.8 GB each. Run
it:

- after a change to what `otel-lgtm-update` does to a stack, to the example, or to the dashboard;
- before you update your own stack, if [GitHub](#ci-and-dependabot) has not rehearsed the new release
  yet: pull that first, and the rehearsal goes to it.

### Linters

`tests/test_lint.py` runs eight checks over the whole repository, so a finding fails the tests, here
and in CI:

| Linter | Checks |
| --- | --- |
| [ShellCheck](https://www.shellcheck.net) | the scripts, and those of the tests |
| [shfmt](https://github.com/mvdan/sh) | their formatting |
| [ruff](https://docs.astral.sh/ruff/) | the Python, and its formatting |
| [mypy](https://mypy.readthedocs.io/en/stable/) | the Python's types |
| [rumdl](https://rumdl.dev) | the docs: their Markdown, links and anchors, and the shell and JSON in their code blocks |
| [actionlint](https://github.com/rhysd/actionlint) | the CI workflow: its keys, its expressions and the shell in its steps |
| [zizmor](https://docs.zizmor.sh) | the security of the CI workflow and of Dependabot's settings |

Some findings they can fix themselves. Review what they changed, as you would any other diff:

```shell
uv run ruff check --fix
uv run ruff format
uv run rumdl fmt
uv run shfmt --write bin tools tests/standins tests/guards
uv run pytest tests/test_lint.py   # what is left, in a few seconds
```

Every stable rule of ruff, mypy and rumdl is on, and `pyproject.toml` gives the reason beside each
exception. zizmor runs at its strictest. So fix a finding rather than silence it, and where a rule is
wrong for one line, say why on that line.

### CI and Dependabot

CI (`.github/workflows/ci.yml`) runs `uv run pytest` on every push to `main` and on every pull
request, twice: on GitHub's newest Ubuntu, and in a container with Debian 13, whose Bash 5.2 and
Podman 5.4 are the oldest that the README names. A new push to a pull request cancels the run that it
replaces.

The rehearsal has a workflow of its own (`.github/workflows/rehearsal.yml`), on the two newest
releases of the image. It runs every Saturday, since upstream's releases come on Fridays, and for a
pull request that changes what it tests. No merge waits for it. If a weekly run fails, GitHub mails
whoever last changed its schedule.

Dependabot (`.github/dependabot.yml`) proposes updates to the pinned actions and to `uv.lock` every
Monday morning, each tested by CI. It leaves out versions less than a week old, by when a broken or
hijacked release has usually been found.

## The notice

`otel-lgtm-update-check` writes `~/.cache/otel-lgtm-updates/notice`, and
[claude-statusline](https://github.com/Machai-Kydoimos/claude-statusline) reads it. The script's
header describes the format. A change to it needs one there too.

## The dashboard

Change it in Grafana, save it, and write it back to the file:

```shell
curl -fsS http://127.0.0.1:3000/api/dashboards/uid/claude-code-usage |
  jq -S '.dashboard | .id = null' > dashboards/claude-code-usage.json
```

That sorts its keys, so the diff shows little besides your change. `tests/test_repository.py` checks
what is easy to get wrong: that it asks only the datasources that the image has, that no chart leaves
out some of the time, and that the figures at the top are about now.

The README's picture, `docs/dashboard.png`, shows made-up data from a throwaway stack. Never take one
of your own stack: it shows your costs.

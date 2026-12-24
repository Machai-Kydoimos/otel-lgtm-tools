# What is known about the stack

Written on 2026-12-22 by the Claude Code session that added the Tempo check to `otel-lgtm-update`,
on Fedora 43 with Podman 5.8.10 and otel-lgtm 0.43.0 and 0.44.0. "Source" means read in the image's
scripts or in Tempo's code, "tested" means tried on a copy or on a throwaway stack.

## How the pieces fit

- `otel-lgtm-update-check` runs daily from `otel-lgtm-update-check.timer`. It writes
  `~/.cache/otel-lgtm-updates/notice` and sends a desktop notification. The header of the script
  documents the format of the notice.
- claude-statusline reads that notice (`statusline.sh`, "otel-lgtm update notice"), so a new format
  needs a change there too. It calls the notice stale after 3 days.
- Both run from `~/.local/bin`, where `tools/install.sh` copies them. The service has that path in it.
- `otel-lgtm-update VERSION` is run by hand. At the end it starts `otel-lgtm-update-check.service`,
  to refresh the notice.
- The dashboard is in the live Grafana's database only (version 3 on 2026-12-22). The file here is
  an export with its `id` cleared, so a change to it shows up there only after an import. It needs
  the datasource uids `loki` and `prometheus`, which the image provides.

## What the scripts expect

- `~/.config/containers/systemd/otel-lgtm.container`, or the file that `OTEL_LGTM_QUADLET` names,
  with exactly one line `Image=docker.io/grafana/otel-lgtm:<release>`.
- In that file, a named volume on `/data`, and published ports for 3000 (Grafana) and 4318 (OTLP
  over HTTP). `otel-lgtm-update` reads these, the container's name and the unit's from what quadlet
  makes of the file.
- Optional: `PROMETHEUS_EXTRA_ARGS` and `TEMPO_EXTRA_ARGS`, in that file or in a drop-in
  (`otel-lgtm.container.d/*.conf`).
- Grafana without a login. The image allows that by default, as Admin (source); the scripts reach
  Prometheus, Loki and Tempo through its `/api/datasources/proxy/uid/<uid>/`.

## The image

- `run-all.sh` stops the whole container when any component exits, at start-up or later (source).
  One bad flag for Tempo therefore takes the stack down.
- `run-tempo.sh` splits `TEMPO_EXTRA_ARGS` at spaces and adds it to Tempo's command line (source).
  The image's README documents these variables under "Customize backend configuration".
- The image has no `tar`: `podman exec … tar` fails, `podman cp` works.
- It takes 2.8 GB per release.
- Upstream signs the digest of the multi-platform index, not that of the image for one platform.
  Podman lists both under `RepoDigests` (tested on 0.44.0). `cosign verify` takes about 3 s, and its
  exit status does not tell a wrong signature from a missing network: both are 1.

## Tempo's retention

- `-backend-worker.compaction.block-retention` is the flag that deletes traces; the default is 336h
  (14 days). `-backend-scheduler.provider.work.compaction.block-retention` looks the same, but
  nothing deletes by it (source). In the 8760h test below it stood at 14 days, and nothing was
  deleted.
- **Never set it to 0: that deletes every trace.** The code has no exception for 0, so every
  finished block counts as too old (source; never tried).
- It takes hours, not years: a year is `8760h`, and `1y` is refused.
- Tempo exits with 2 on a flag that it refuses. `tempo <flags> -version` tries flags without
  starting anything.
- The value in force is on `/status/config`: `block_retention` under `backend_worker:`. The
  scheduler's is on the same page.
- Tested on a copy of the data: a limit of 168h marked exactly the 38 of 106 blocks that were older,
  and 8760h marked none of 2,756 blocks up to 364 days old.
- Tempo rewrites its block index every 5 s. With a year of blocks that cost 2.4% of one core and 4.7
  GB of writes a day.
- The live stack has had `8760h` since 2026-12-22, in the drop-in `tempo-retention.conf`. 0.43.0
  accepts it too, so a rollback to that release works (tested).

## Counting traces

- `/api/metrics/query?q={…} | count_over_time()&start=…&end=…` counts spans. A query may cover 24 h
  at most, and a day without spans comes back without a `series` (tested on 0.44.0).
- 364 of them on one connection take 0.6 s, with 11 days of traces. Asked again 20 s later for the
  same days, only the newest had changed: spans arrive when they end, so it had grown.

## Quadlet

- `/usr/libexec/podman/quadlet -dryrun -user` prints the units that it would make.
  `QUADLET_UNIT_DIRS` makes it read another folder; empty means the default ones.
- It writes a space inside a value as `\x20` and puts quotes around the pair, which is why
  `setting()` in `otel-lgtm-update` looks the way it does.
- `SourcePath=` in a unit is the container file that it was made of. Without a `ContainerName=`, the
  container is called `systemd-%N`, where `%N` is the unit's name without `.service`.
- It also reads `$XDG_RUNTIME_DIR/containers/systemd`, which is gone after a reboot: a good place
  for test units.

## Backups and rollback

- The rollback commands were run as printed, from 0.44.0 back to 0.43.0 on a throwaway stack: data,
  dashboards and retention were all there.
- Grafana's database does not use a write-ahead log (checked in a backup), so putting back the one
  file is safe.
- The restart left a gap of 6 to 7 seconds. The script's header says 10 to 15.

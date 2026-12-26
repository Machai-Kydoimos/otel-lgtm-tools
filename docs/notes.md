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
- Optional: `PROMETHEUS_EXTRA_ARGS`, `LOKI_EXTRA_ARGS` and `TEMPO_EXTRA_ARGS`, in that file or in a
  drop-in (`otel-lgtm.container.d/*.conf`).
- Grafana without a login. The image allows that by default, as Admin (source);
  `otel-lgtm-update` reaches Prometheus, Loki and Tempo through its
  `/api/datasources/proxy/uid/<uid>/`, and stops before it changes anything when it cannot.
- `curl`, `jq`, `podman` and `sqlite3`. `cosign` 3 or later is optional: without it, the image's
  signature is not checked.
- Bash 5.2 or later. Before 5.3, a bare `return` in a function that a trap calls hands on the status
  of the command that sprang the trap, not of the last one in the function (tested on 5.2.37).

## The image

- `run-all.sh` stops the whole container when any component exits, at start-up or later (source).
  One bad flag for Prometheus, Loki or Tempo therefore takes the stack down.
- `run-tempo.sh` splits `TEMPO_EXTRA_ARGS` at spaces and adds it to Tempo's command line. The others'
  scripts do the same with theirs (source). The image's README documents these variables under
  "Customize backend configuration".
- The image has no `tar`: `podman exec … tar` fails, `podman cp` works.
- It takes 2.8 GB per release, and about 1 GB of memory when it runs.
- Its collector accepts metrics that tell only what was added since the last time (delta temporality)
  and answers 200, but Prometheus never gets them, and nothing says so (tested on 0.44.0). That is
  Claude Code's default, hence `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative`.
- Grafana, Loki, Tempo and Pyroscope send usage reports to Grafana Labs by default. SECURITY.md has
  the settings that stop them (tested on 0.44.0).
- Upstream signs the digest of the multi-platform index, not that of the image for one platform.
  Podman lists both under `RepoDigests` (tested on 0.44.0). `cosign verify` takes about 3 s, and its
  exit status does not tell a wrong signature from a missing network: both are 1.

## How long data is kept

| Data                 | By default | For a year                                         | Older data goes      |
| -------------------- | ---------- | -------------------------------------------------- | -------------------- |
| Metrics (Prometheus) | 15 days    | `--storage.tsdb.retention.time=1y`                 | as soon as it starts |
| Logs (Loki)          | for good   | nothing to set                                     | never                |
| Traces (Tempo)       | 14 days    | `-backend-worker.compaction.block-retention=8760h` | within the hour      |

The live stack keeps a year of traces since 2026-12-22, and a year of metrics since 2026-12-25.
`otel-lgtm-update` says what is in force, before and after the restart.

## Prometheus's retention

- It deletes every block of metrics that ended that long before its newest finished block did, and
  looks for them right when it starts. With 15 days instead of a year, the older ones were gone after
  0.2 s (tested on a copy). So `otel-lgtm-update` first starts the new Prometheus without the data,
  and asks it for how long it would keep them.
- 3.17.0 calls the flag deprecated, in favor of `storage.tsdb.retention.time` in the configuration
  file. If both are set, the file wins (tested): should the image's `prometheus.yaml` ever set a
  shorter time, the flag has no effect. A file of one's own would avoid that, but then miss what
  upstream changes in theirs.
- It exits with 1 or 2 on a flag or value that it refuses. `--version` does not notice a wrong value.
- `/api/v1/status/runtimeinfo` has what is in force, as `1y`, or `1y or 10GiB` with a limit for the
  size.
- Older metrics can go back in: in a backup, each folder `prometheus/01…` is a block, and
  `meta.json` in it has the time that it covers. A running Prometheus finds blocks that are moved
  into its folder within a minute (tested). They should end before the oldest one there begins. On
  2026-12-25 the live stack got back what it had deleted since 2026-11-20 that way.
- With a year, it merges blocks until they cover up to 20 days, instead of 18 hours. A copy with 49
  blocks had 8 some minutes later, and still gave the same answers (tested).

## Loki's limits

- It deletes nothing: `/config` has `retention_enabled: false` for its compactor.
- One query may cover 30 days (`max_query_length`); a longer one fails with "the query time range
  exceeds the limit". `-store.max-query-length=8784h` makes that a year.
- Charts in a browser stay within the 30 days in any case: Grafana splits their queries into single
  days (its feature `lokiQuerySplitting`). For the dashboard over a year that makes 1,837 requests,
  which took 42 s. With `GF_FEATURE_TOGGLES_lokiQuerySplitting=false` in the container's environment
  it was 12 requests in 5 s, with the same values; but then a year does need the longer limit. (Tested
  on 2026-12-25 with a made-up year of 24,000 API requests.)
- `-verify-config` tries flags without starting anything. It exits with 2 on one that it refuses, and
  with 1 when the configuration as a whole is wrong.

## The dashboard

- Each point of a chart is about all the time until the next one, so nothing is left out: that is an
  hour when it shows a day, and a day when it shows a year. Until 2026-12-25 it was a fixed hour, so
  over a year only one hour in twelve showed.
- Its tiles are about now, whatever time the charts show.
- Its bars stand where their time begins, by a negative `offset`. Loki takes `-24h` or milliseconds,
  but not `-1d`, which is how Grafana would write a step of a day (tested).
- Bars of 3 hours and more count from midnight UTC in the charts from Loki, and from local midnight
  in those from Prometheus.
- Sums from Loki are exact. Those from Prometheus are an estimate by `increase()`: 0.5 to 2% above
  what was made up for the test, and more for a single bar.
- Grafana draws no bar wider than 200 pixels. It writes "Data outside time range" across the charts
  by the day when they show less than a day, because their only bar begins before that.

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
- On the live stack it is set in the drop-in `tempo-retention.conf`. 0.43.0 accepts it too, so a
  rollback to that release works (tested).

## Counting traces

- `/api/metrics/query?q={…} | count_over_time()&start=…&end=…` counts spans. A query may cover 24 h
  at most, and a day without spans comes back without a `series`, or with one that has no `value`
  (tested on 0.44.0).
- 364 of them on one connection take 0.6 s, with 11 days of traces. Asked again 20 s later for the
  same days, only the newest had changed: spans arrive when they end, so it had grown.
- The newest 15 minutes (`query_backend_after`) are counted from Tempo's live store alone, and that
  starts empty: a minute after a restart, 0 of 141 spans were counted. So `otel-lgtm-update` compares
  the days up to an hour before.
- After a start, Tempo says that it is ready within 2 s, but took 3 to 23 s to find its blocks. Until
  then it counts 0, with status 200.
- Asked about a time from which it has a block in a format that it does not know, Tempo counts
  nothing: it answers HTTP 500, such as "vParquet99 is not a valid block version" (tested with that
  made-up format). It counts the other days as always.
- A span that is more than 2 minutes old when it arrives is filed under the time of its arrival
  (`ingestion_time_range_slack`). Made-up old ones need another value there, in Tempo's
  configuration file (tested).

## What a restart loses

- What is sent until the collector answers again: 6.4 to 6.7 s by the script's clock, 5.4 to 5.6 s
  for made-up sessions that kept sending (measured in the rehearsal). Claude Code's metrics are
  running totals, so the next ones make up for it. Whether it sends logs and traces again is not
  known.
- The newest traces. Tempo's live store finishes a block every 30 to 35 s, and only then writes it to
  `/data/tempo/blocks`. The rest is in `/var/tempo/live-store`, which is not on the volume: of 912
  spans that were all at least 10 s old, 738 were left after a restart (tested).
- `-live-store.wal.path=/data/tempo/live-store/traces` in `TEMPO_EXTRA_ARGS` puts that on the volume,
  and then only the last moment before the stop is lost. In 15 restarts under made-up sessions that
  kept sending, 12 of 1,438 accepted sendings were missing, none of them from more than 0.1 s before
  it: the collector passes on what it has every 0.2 s, and the image stops it together with Tempo.
- **But that flag can keep the stack down after a rollback.** Tempo gives up when its live store has
  a finished block in a format that it does not know, as a newer Tempo may leave one, and the image
  then stops the whole stack (tested with a made-up format; 0.43.0 and 0.44.0 have the same one).
  Without the flag Tempo starts, since it does not open its regular blocks for that (tested).
  A container that was killed, an empty file or garbage in the live store do not stop it (tested).

## Quadlet

- `/usr/libexec/podman/quadlet -dryrun -user` prints the units that it would make.
  `QUADLET_UNIT_DIRS` makes it read another folder; empty means the default ones.
- It writes a space inside a value as `\x20` and puts quotes around the pair, which is why
  `setting()` in `otel-lgtm-update` looks the way it does.
- `SourcePath=` in a unit is the container file that it was made of. Without a `ContainerName=`, the
  container is called `systemd-%N`, where `%N` is the unit's name without `.service`.
- It also reads `$XDG_RUNTIME_DIR/containers/systemd`, which is gone after a reboot: a good place
  for test units.

## Podman's umask

- `podman unshare` gives its command a umask of 0022, whatever the caller's is (tested on 5.8.10). So
  a file that nobody else may read has to be there, with its mode, before the command writes into it.

## Backups and rollback

- `uv run pytest -m rehearsal` updates throwaway stacks from 0.43.0 to 0.44.0 and goes back, once with
  `--rollback` and once with the commands that its dry run prints. On 2026-12-25 data, dashboards and
  retention were all there each time.
- GitHub's runner can do that as it is: its user has a running systemd, and Podman is set up (tested
  on Ubuntu 26.04 on 2026-12-27). It takes 3 minutes there, and 1 to pull both releases.
- A made-up release whose `prometheus.yaml` keeps 15 days was refused before anything changed. With
  that check switched off, a session of 300 days ago was gone after the restart, `otel-lgtm-update`
  said so, and it was back after `--rollback` and the command that it prints for the backup (tested
  on 2026-12-25).
- Grafana's database does not use a write-ahead log (checked in a backup), so putting back the one
  file is safe.

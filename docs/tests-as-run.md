# The tests of 2026-12-22, as they were run

A record, not scripts to run: these are the commands that tested the Tempo check, typed by hand and never tidied.
`<scratch>` stands for a temporary folder, and `<scratch>/tempo-retention.conf` is a drop-in with
`Environment=TEMPO_EXTRA_ARGS=-backend-worker.compaction.block-retention=8760h` under `[Container]`. Turning them into
scripts is in [todo.md](todo.md); this file can go once that is done.

## Eight dry runs on stand-in container files

All eight did what they should: 1, 5, 6 and 7 passed, 2, 3, 4 and 8 stopped with an error. Reads the live stack for its baseline.

```bash
S=<scratch>
N="$S/neg"; mkdir -p "$N/bin-ignores" "$N/bin-notpulled" "$N/backups"
printf '#!/bin/bash\nif [[ "$*" == *"/otel-lgtm/run-tempo.sh"* ]]; then echo "exec ./tempo/tempo --config.file=./tempo-config.yaml"; exit 0; fi\nexec /usr/bin/podman "$@"\n' > "$N/bin-ignores/podman"
printf '#!/bin/bash\nif [[ "$1 $2" == "image exists" ]]; then exit 1; fi\nexec /usr/bin/podman "$@"\n' > "$N/bin-notpulled/podman"; chmod +x "$N"/bin-*/podman
mk() { mkdir -p "$N/$1/otel-lgtm.container.d"; printf '[Container]\nImage=docker.io/grafana/otel-lgtm:0.44.0\nContainerName=otel-lgtm\n%s\n' "$2" > "$N/$1/otel-lgtm.container"; [ -z "${3:-}" ] || printf '[Container]\n%s\n' "$3" > "$N/$1/otel-lgtm.container.d/t.conf"; }
P='Environment=PROMETHEUS_EXTRA_ARGS=--enable-feature=created-timestamp-zero-ingestion'; W=-backend-worker.compaction.block-retention
mk 1-dropin "$P" "Environment=TEMPO_EXTRA_ARGS=$W=8760h"; mk 2-unknown-flag "$P" "Environment=TEMPO_EXTRA_ARGS=-compactor.compaction.block-retention=8760h"; mk 3-bad-value "$P" "Environment=TEMPO_EXTRA_ARGS=$W=1y"; mk 4-image-ignores-it "$P" "Environment=TEMPO_EXTRA_ARGS=$W=8760h"
mk 5-quoted-in-main "Environment=\"PROMETHEUS_EXTRA_ARGS=--enable-feature=a --storage.tsdb.retention.time=90d\" \"TEMPO_EXTRA_ARGS=$W=8760h -log.level=warn\""; mk 6-not-set "$P"; mk 7-not-pulled "$P" "Environment=TEMPO_EXTRA_ARGS=$W=8760h"; mk 8-broken-file "NoSuchKey=1"
run() { local c=$1 path=$PATH; case $c in 4-*) path="$N/bin-ignores:$PATH";; 7-*) path="$N/bin-notpulled:$PATH";; esac; PATH=$path OTEL_LGTM_QUADLET="$N/$c/otel-lgtm.container" OTEL_LGTM_BACKUPS="$N/backups" timeout 50 "bin/otel-lgtm-update" --dry-run 0.44.0 > "$N/$c.log" 2>&1; echo "exit $?" >> "$N/$c.log"; }
for c in 1-dropin 2-unknown-flag 3-bad-value 4-image-ignores-it; do run $c & done; wait; for c in 5-quoted-in-main 6-not-set 7-not-pulled 8-broken-file; do run $c & done; wait
for c in 1-dropin 2-unknown-flag 3-bad-value 4-image-ignores-it 5-quoted-in-main 6-not-set 7-not-pulled 8-broken-file; do echo "### $c"; grep -E 'EXTRA_ARGS|Tempo|ERROR|^exit' "$N/$c.log" | grep -v 'Back up' | cut -c1-230; done
```

## A throwaway stack beside the live one

The `sed` makes a copy of the script with the names and ports of the throwaway stack, which removes no images.

```bash
set -e; S=<scratch>; E="$S/e2e"; Q=$XDG_RUNTIME_DIR/containers/systemd; mkdir -p "$E/backups" "$E/bin-short"
sed -e 's#^UNIT=.*#UNIT=otel-lgtm-test.service#' -e 's#^VOLUME=.*#VOLUME=lgtm-test-data#' -e 's#^G=.*#G=http://127.0.0.1:13000#' -e 's#^ROLLBACK_REPO=.*#ROLLBACK_REPO=localhost/otel-lgtm-test#' -e 's#podman exec otel-lgtm #podman exec otel-lgtm-test #g' -e 's#127\.0\.0\.1:4318#127.0.0.1:14318#g' -e 's#systemctl --user start otel-lgtm-update-check.service#true#' -e 's#image) podman rmi "$what"#image) echo "TEST COPY: would remove $what"#' "bin/otel-lgtm-update" > "$E/update-test"; chmod +x "$E/update-test"
echo "lines that differ in the test copy: $(diff "bin/otel-lgtm-update" "$E/update-test" | grep -c '^>')"; echo "mentions of the live stack left in it: $(grep -vE '^ *#' "$E/update-test" | grep -cE 'exec otel-lgtm |127\.0\.0\.1:(3000|4318)|otel-lgtm\.service|podman rmi' || true)"
command ls -A $XDG_RUNTIME_DIR/containers | tr '\n' ' '; mkdir -p "$Q/otel-lgtm-test.container.d"
cat > "$Q/otel-lgtm-test.container" <<'EOF'
[Unit]
Description=Throwaway copy of the telemetry stack, to test otel-lgtm-update

[Container]
Image=docker.io/grafana/otel-lgtm:0.43.0
ContainerName=otel-lgtm-test
PublishPort=127.0.0.1:13000:3000
PublishPort=127.0.0.1:14317:4317
PublishPort=127.0.0.1:14318:4318
Volume=lgtm-test-data:/data
Environment=PROMETHEUS_EXTRA_ARGS=--enable-feature=created-timestamp-zero-ingestion

[Service]
Restart=on-failure
EOF
cp "$S/tempo-retention.conf" "$Q/otel-lgtm-test.container.d/tempo-retention.conf"
podman volume create lgtm-test-data >/dev/null; M=$(podman volume inspect lgtm-test-data --format '{{.Mountpoint}}'); podman unshare tar -C "$M" -xzf <a 0.43.0 backup>.tar.gz; podman unshare sh -c "ls '$M'" | tr '\n' ' '; echo
systemctl --user daemon-reload; systemctl --user start otel-lgtm-test.service; for u in api/health api/datasources/proxy/uid/loki/loki/api/v1/labels api/datasources/proxy/uid/prometheus/api/v1/status/buildinfo api/datasources/proxy/uid/tempo/ready; do curl -m 5 --retry 45 --retry-delay 1 --retry-all-errors -fs -o /dev/null "http://127.0.0.1:13000/$u" && echo "test stack ready: $u"; done; podman exec otel-lgtm-test printenv LGTM_VERSION
```

## The update, 0.43.0 to 0.44.0

Passed all seven steps.

```bash
S=<scratch>; E="$S/e2e"; export OTEL_LGTM_QUADLET=$XDG_RUNTIME_DIR/containers/systemd/otel-lgtm-test.container OTEL_LGTM_BACKUPS="$E/backups"; t0=$(date +%s); "$E/update-test" --yes 0.44.0 > "$E/r1.log" 2>&1; echo "exit $? after $(( $(date +%s) - t0 )) s"; cat "$E/r1.log"; echo "=== the live stack:"; systemctl --user show otel-lgtm.service -p ActiveState -p ActiveEnterTimestamp
```

## A check that fails, then the printed rollback commands

A stand-in `curl` makes Tempo look as if it had lost its setting: the script stopped with the right error. The rollback commands of the update before it brought 0.43.0 back with its data.

```bash
S=<scratch>; E="$S/e2e"; export OTEL_LGTM_QUADLET=$XDG_RUNTIME_DIR/containers/systemd/otel-lgtm-test.container OTEL_LGTM_BACKUPS="$E/backups"
printf '#!/bin/bash\nif [[ "$*" == *"tempo/status/config"* ]]; then /usr/bin/curl "$@" | sed s/8760h0m0s/336h0m0s/; else exec /usr/bin/curl "$@"; fi\n' > "$E/bin-short/curl"; chmod +x "$E/bin-short/curl"
echo "##### Tempo back at 14 days after the update"; PATH="$E/bin-short:$PATH" "$E/update-test" --yes 0.44.0 > "$E/r2.log" 2>&1; echo "exit $?"; sed -n '/6\/7/,$p' "$E/r2.log" | cut -c1-260
echo; echo "##### the rollback commands from the update's own output"; sed -n '/^To roll back/,/^The previous image/{/^  /p}' "$E/r1.log" > "$E/rollback.sh"; echo "commands: $(wc -l < "$E/rollback.sh"), of which naming the live stack: $(grep -cE 'lgtm-data|otel-lgtm\.(service|container)' "$E/rollback.sh")"
if [ "$(grep -cE 'lgtm-data|otel-lgtm\.(service|container)' "$E/rollback.sh")" = 0 ]; then bash -e "$E/rollback.sh"; echo "rollback exit $?"; P=http://127.0.0.1:13000/api/datasources/proxy/uid; for u in http://127.0.0.1:13000/api/health $P/loki/loki/api/v1/labels $P/prometheus/api/v1/status/buildinfo $P/tempo/ready; do curl -m 5 --retry 45 --retry-delay 1 --retry-all-errors -fs -o /dev/null "$u" || echo "NOT READY $u"; done
echo "running: $(podman exec otel-lgtm-test printenv LGTM_VERSION)"; echo "dashboards: $(curl -fsS "http://127.0.0.1:13000/api/search?type=dash-db" | jq length)"; echo "sessions (14d): $(curl -fsS --get "$P/prometheus/api/v1/query" --data-urlencode 'query=count(count by (session_id) (max_over_time(claude_code_cost_usage_USD_total[14d])))' | jq -r '.data.result[0].value[1]')"; echo "Tempo retention: $(curl -fsS "$P/tempo/status/config" | grep -E '^ +block_retention' | tail -1 | tr -s ' ')"; echo "traces on 2026-12-11: $(curl -fsS --get "$P/tempo/api/search" --data-urlencode 'q={ resource.service.name = "claude-code" }' -d start=$(date -d 2026-12-11 +%s) -d end=$(date -d 2026-12-12 +%s) -d limit=5000 | jq '.traces|length')"; M=$(podman volume inspect lgtm-test-data --format '{{.Mountpoint}}'); echo "Grafana database: $(podman unshare sqlite3 "file:$M/grafana/data/grafana.db?mode=ro" 'pragma integrity_check')"; fi
```

## Clean-up

```bash
systemctl --user stop otel-lgtm-test.service; echo "stop exit $?"; podman ps --format '{{.Names}} {{.Status}}'
```

```bash
rm $XDG_RUNTIME_DIR/containers/systemd/otel-lgtm-test.container $XDG_RUNTIME_DIR/containers/systemd/otel-lgtm-test.container.bak-2026-12-22-095012 $XDG_RUNTIME_DIR/containers/systemd/otel-lgtm-test.container.d/tempo-retention.conf && rmdir $XDG_RUNTIME_DIR/containers/systemd/otel-lgtm-test.container.d $XDG_RUNTIME_DIR/containers/systemd && systemctl --user daemon-reload && echo done
```

```bash
podman volume rm lgtm-test-data && podman rmi localhost/otel-lgtm-test:rollback-v0.43.0 localhost/otel-lgtm-test:rollback-v0.44.0
```

## Pressing Ctrl-C on a real terminal

`sigint.sh` was a small script with the same ERR trap as `otel-lgtm-update` and a long `sleep`: it ended by signal 2 and printed nothing.

```bash
S=<scratch>; cat > "$S/tempo-test-scripts/ctrl_c.py" <<'EOF'
"""Run a command on a terminal of its own, press Ctrl-C after a second, and print what it says."""
import os, pty, select, sys, time
pid, fd = pty.fork()
if pid == 0:
    os.execv(sys.argv[1], sys.argv[1:])
out, start, pressed = b"", time.time(), False
while time.time() - start < 8:
    if not pressed and time.time() - start > 1:
        os.write(fd, b"\x03"); pressed = True
    if select.select([fd], [], [], 0.2)[0]:
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        out += data
_, status = os.waitpid(pid, 0)
print("output:", out.decode(errors="replace").strip() or "(nothing)")
print("ended by signal" if os.WIFSIGNALED(status) else "exit", os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.WEXITSTATUS(status))
EOF
python3 -I "$S/tempo-test-scripts/ctrl_c.py" "$S/sigint.sh"
```

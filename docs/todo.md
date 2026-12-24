# Questions and TODO

Written on 2026-12-22 by the Claude Code session that added the Tempo check to `otel-lgtm-update`
and reviewed the rest of that script. What is done since then says so, with its date.

## Questions for the owner

1. **The problems below:** should they all be fixed? The owner was asked on 2026-12-22 and has not
   decided yet.
2. **GitHub:** may the session create the public repository `Machai-Kydoimos/otel-lgtm-tools` and
   push to it?
3. **Installing:** how should `~/.local/bin` follow this repository: copies made by an installer, as
   in claude-statusline, or links?
4. **Other people's setups:** settled on 2026-12-24. The names of the unit, volume and container and
   the ports were fixed in the script; now it reads them from the container file, so they need no
   settings, and the tests run the script itself.
5. **Container file, retention drop-in, timer and service:** the owner left them out on 2026-12-22.
   Should there be a made-up example, so that others can set this up?
6. **Signatures:** if `cosign` is missing or cannot do its check, should the update stop, or only
   say so?
7. **Backups:** they include Tempo's traces, now kept for a year instead of 14 days, so each backup
   will grow. Is it still right to keep all of that, three times?
8. **claude-statusline:** its README says that no update checker ships with it. Should it link here
   once this is public?

## TODO

Line numbers are those of `bin/otel-lgtm-update` in commit fc58886.

### First

- [x] Run `otel-lgtm-update --dry-run 0.44.0` against the owner's real container file, with the
      installed copy. Passed on 2026-12-24, with the lines "TEMPO_EXTRA_ARGS: still passed to Tempo"
      and "the new Tempo accepts it".

### Problems in the updater, most serious first

- [x] **1. Running it again for the pinned release deleted the way back.** That happened after an
      update that failed its checks, or to apply a changed setting: `stale` (line 142) spared only
      the pinned release, and `rollback_help` (line 113) said that there is no older one. Fixed on
      2026-12-24: it prunes nothing then, and the new `--rollback` finds the last update's backup by
      itself.
- [x] **2. A failed backup counted as a backup.** If step 3 failed (lines 287 to 296), its partial
      file stayed and was one of the three that are kept, so two failures could push out all the
      good ones. Fixed on 2026-12-24: the files get their names once both are complete, and a run
      that stops early leaves nothing.
- [ ] **3. Tempo's traces are not compared before and after.** Prometheus, Loki and Grafana are
      (step 6), so nobody would notice a new Tempo that cannot read the older traces. Read in the
      code. Proposal: count the traces of a recent window and of the oldest day, at the baseline's
      moment both times.
- [x] **4. Ctrl-C after the stack was changed printed no way back.** The ERR trap (line 135) does not
      see it. Fixed on 2026-12-24: it says how to go on, as after a failed check. A closed terminal
      shows nothing, but `--rollback` works from what is on the disk.
- [ ] **5. A service that accepts connections but never answers makes it wait forever.** The `curl`
      calls in lines 333 and 345 have no time limit per try. Tested. Proposal: add `-m 10`, and
      `--retry-max-time` so that the "2 minutes" and "3 minutes" in the messages are true.
- [ ] **6. The image's signature is not checked.** The image's README has the `cosign verify`
      command ("Verifying Container Image Signatures"). Run by hand for 0.44.0 on 2026-12-22 it
      passed, and the signed digest was the local image's.
- [ ] **7. "no image … on Docker Hub" also appears when the network is down** (line 202), and stops
      a re-run that needs no download. Read in the code. Proposal: tell 404 from other answers, as
      `otel-lgtm-update-check` does in its lines 127 to 134, and carry on if the image is already
      there.
- [x] **8. The check after re-pinning can pass for the wrong unit** (line 316). It looked for the
      release in everything that quadlet prints, and ignored `OTEL_LGTM_QUADLET`. Fixed on
      2026-12-24: it looks only at the command of this stack's unit.
- [ ] Correct "about 10-15 s" in the header (line 20): see docs/notes.md.

### The rest

- [ ] Turn the throwaway stack in docs/tests-as-run.md into a script, then delete that file. Its dry
      runs are tests since 2026-12-24 (tests/test_update.py). Ideas that have not been tried:
  - Made-up telemetry sent over OTLP instead of the owner's backup.
  - Stand-ins for `podman`, `systemctl` and `curl` that refuse every command naming the live unit,
    container, volume or ports, so that a mistake fails the test instead of touching the live stack.
  - One run could cover it all: an update that fails its last check, the printed rollback, then an
    update that passes.
- [ ] Write a test for each problem above together with its fix.
- [ ] Review `otel-lgtm-update-check`. It has been read, not reviewed.
- [ ] Set up CI once the repository is on GitHub. claude-statusline is the model: actions pinned by
      commit, read-only permissions, ShellCheck. The tests need Podman for its quadlet, which GitHub's
      Ubuntu 26.04 runner has (5.7.0, on 2026-12-24). Find out whether it can run the throwaway
      stack too.
- [ ] Write a full README: requirements, a setup example (question 5), installing (question 3),
      importing the dashboard.
- [ ] Before the first push, look through the whole history for private data.

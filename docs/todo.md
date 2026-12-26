# Questions and TODO

Written on 2026-12-22 by the Claude Code session that added the Tempo check to `otel-lgtm-update`
and reviewed the rest of that script. What is done since then says so, with its date.

## Questions for the owner

1. **The problems below:** settled on 2026-12-24. All of them get fixed.
2. **GitHub:** settled on 2026-12-24. The public repository `Machai-Kydoimos/otel-lgtm-tools` came
   last, after the full README and CI: on 2026-12-25, with the owner's OK.
3. **Installing:** settled on 2026-12-24. `~/.local/bin` gets copies, made by `tools/install.sh`:
   with links, switching branches would change what the daily check runs.
4. **Other people's setups:** settled on 2026-12-24. The names of the unit, volume and container and
   the ports were fixed in the script; now it reads them from the container file, so they need no
   settings, and the tests run the script itself.
5. **Container file, retention drop-in, timer and service:** settled on 2026-12-24. The owner left
   theirs out on 2026-12-22; the full README gets a made-up example, so that others can set this up.
6. **Signatures:** settled on 2026-12-24. A check that fails stops the update; without `cosign` it
   only says so.
7. **Backups:** settled on 2026-12-24. They include Tempo's traces, now kept for a year instead of 14
   days, so each will grow; so will the metrics (question 10). The updater still keeps all of that,
   three times.
8. **claude-statusline:** settled on 2026-12-24. Its README says that no update checker ships with it.
   It gets a link to this repository once that is public.
9. **Traces at a restart:** settled on 2026-12-25. Each one loses the traces of up to half a minute
   before it, and that stays so: the flag for Tempo that would keep them can keep the stack down after
   a rollback. See "What a restart loses" in docs/notes.md.
10. **Metrics:** settled on 2026-12-25. Prometheus's default of 15 days was not intended: it keeps a
    year now, as Tempo does. Loki keeps everything anyway, and a chart of it may cover a year.
11. **The dashboard over a long time:** settled on 2026-12-25. Its charts by the hour left out most
    hours over a year. Now each bar adds up all the time until the next one, and the charts by the day
    have one bar for each. See "The dashboard" in docs/notes.md.

## TODO

Line numbers are those of `bin/otel-lgtm-update` in commit fc58886.

### First

- [x] Run `otel-lgtm-update --dry-run 0.44.0` against the owner's real container file, with the
      installed copy. Passed on 2026-12-24, with the lines "TEMPO_EXTRA_ARGS: still passed to Tempo"
      and "the new Tempo accepts it".

### Problems in the updater, most serious first

"Fixed" means in `bin/`. A copy in `~/.local/bin` has a problem until `tools/install.sh` replaces it;
`tools/install.sh -n` shows whether that is still to be done.

- [x] **1. Running it again for the pinned release deleted the way back.** That happened after an
      update that failed its checks, or to apply a changed setting: `stale` (line 142) spared only
      the pinned release, and `rollback_help` (line 113) said that there is no older one. Fixed on
      2026-12-24: it prunes nothing then, and the new `--rollback` finds the last update's backup by
      itself.
- [x] **2. A failed backup counted as a backup.** If step 3 failed (lines 287 to 296), its partial
      file stayed and was one of the three that are kept, so two failures could push out all the
      good ones. Fixed on 2026-12-24: the files get their names once both are complete, and a run
      that stops early leaves nothing.
- [x] **3. Tempo's traces were not compared before and after.** Prometheus, Loki and Grafana were
      (step 6), so nobody would have noticed a new Tempo that cannot read the older traces. Fixed on
      2026-12-24: it counts the spans of each day that Tempo keeps, but for the last hour, and says
      which day has fewer, or what Tempo answers if it cannot read them. "Counting traces" in
      docs/notes.md says why it does so.
- [x] **4. Ctrl-C after the stack was changed printed no way back.** The ERR trap (line 135) does not
      see it. Fixed on 2026-12-24: it says how to go on, as after a failed check. A closed terminal
      shows nothing, but `--rollback` works from what is on the disk.
- [x] **5. A service that accepted connections but never answered made it wait forever.** The `curl`
      calls in lines 333 and 345 had no time limit per try. Fixed on 2026-12-24: each try has 10 s,
      and all of them together the 2 or 3 minutes that the messages name.
- [x] **6. The image's signature was not checked.** Since 2026-12-24 it is, after the pull, with the
      `cosign verify` command of the image's README ("Verifying Container Image Signatures").
- [x] **7. "no image … on Docker Hub" also appeared when the network was down** (line 202), and
      stopped a re-run that needs no download. Fixed on 2026-12-24: only a 404 reads as that, and
      Docker Hub is not asked about an image that is here already.
- [x] **8. The check after re-pinning can pass for the wrong unit** (line 316). It looked for the
      release in everything that quadlet prints, and ignored `OTEL_LGTM_QUADLET`. Fixed on
      2026-12-24: it looks only at the command of this stack's unit.
- [x] Correct "about 10-15 s" in the header (line 20): it is 6 to 7 s, measured in the rehearsal.
- [x] **9. Nothing noticed when a new Prometheus or Loki would refuse its settings, or Prometheus
      ignore for how long to keep metrics.** It deletes older ones as soon as it starts. Since
      2026-12-25 all three programs are tried with their settings before the stack is touched, and the
      check of the sessions goes back as far as metrics are kept, not just 14 days.
- [x] **10. With a Bash before 5.3, a failed run could end too early.** Found on 2026-12-25 by running
      the tests on Debian 13, which has 5.2. There, a bare `return` in a function that a trap calls
      hands on the status of what failed, and the script stopped: before it said that there is no
      older release to go back to, and after a Ctrl-C in a rollback with another exit status. Fixed
      on 2026-12-25, and CI has a job on Debian 13.
- [x] **11. Other users could read the backups**, if the home folder let them in. Fixed on 2026-12-25:
      new ones are for their owner alone.

### The rest

- [x] Turn the throwaway stack of 2026-12-22, whose commands were kept in a file here, into a script.
      Since 2026-12-24 `uv run pytest -m rehearsal` updates and rolls back two such stacks, with
      made-up telemetry (tests/test_rehearsal.py), and the dry runs of then are tests
      (tests/test_update.py). So that file is gone since 2026-12-25.
- [x] Write a test for each problem above together with its fix.
- [x] Review `otel-lgtm-update-check`. Done on 2026-12-24: it missed some of upstream's ways to mark
      a security fix, and promised a longer gap than there is.
- [x] Set up CI, with claude-statusline as the model: actions pinned by commit, and read-only
      permissions. Done on 2026-12-25. The tests pass in a container with the Ubuntu 26.04 and the
      Podman 5.7.0 of GitHub's runner.
- [x] After the first push, see that CI passes on GitHub too. Find out whether its runner can run the
      rehearsal. CI passed with the first push, on 2026-12-25. The runner can, as was found out on
      2026-12-27, and a workflow does so every Saturday, with the two newest releases of the image.
- [x] Write a full README: requirements, a setup example (question 5), installing, importing the
      dashboard. Done on 2026-12-25. The example is in `examples/`, and the tests run on its settings.
- [x] Before the first push, look through the whole history for private data, and split the commit
      "Add the Claude Code Usage dashboard": it also had nearly all of the docs that the message of
      the next one describes. Done on 2026-12-25. Nothing private was in there.

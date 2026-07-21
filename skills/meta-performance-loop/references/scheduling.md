# Scheduling reference

These are reference configurations only. Do not install cron entries, launch
agents, services, or background processes automatically.

## Scheduling rules

- Schedule a one-shot invocation. Do not put `--watch-iterations` greater than
  one inside a scheduler.
- Set the working directory to the repository root so `.env`, lineage paths,
  deployment paths, and output paths resolve consistently.
- Keep `META_ACCESS_TOKEN` in `.env` or a protected dotenv file. Never place the
  token in a crontab, plist, service file, process argument, or log.
- Prefer `--run-id` for recurring checks because it is stable while a
  timestamped `deployment_results.json` path may move between deployments.
- Use the same explicit action type, windows, and thresholds on every scheduled
  run until the operator intentionally changes the decision policy.
- Avoid overlapping schedules. The poller's output lock rejects overlap rather
  than making duplicate API calls.
- Redirecting stdout/stderr is optional. Console output contains IDs, statuses,
  and report paths, but no credentials.

Replace every angle-bracket placeholder before using an example.

## Cron example

Open the user's crontab manually with `crontab -e`, then adapt this one-shot
example:

```cron
15 7 * * * cd "/path/to/repo" && /usr/bin/env python3 skills/meta-performance-loop/scripts/poll_meta_performance.py --run-id "<RUN_ID>" --action-type purchase --primary-window last_7d --comparison-window yesterday --min-spend 50 --winner-roas 2 --loser-roas 1 --winner-min-purchases 2 >> outputs/meta-performance/scheduler.log 2>&1
```

The redirection target directory must already exist. Run one successful manual
poll first; that creates `outputs/meta-performance/`.

Cron has a minimal environment. If `python3` or dependencies come from a virtual
environment, replace `/usr/bin/env python3` with that environment's absolute
Python executable. Do not add the token to cron's environment.

## macOS launchd example

Save an adapted plist outside the repository, for example at
`~/Library/LaunchAgents/com.example.meta-performance-loop.plist`. This document
does not install or load it.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.example.meta-performance-loop</string>

  <key>ProgramArguments</key>
  <array>
    <string>/absolute/path/to/python3</string>
    <string>skills/meta-performance-loop/scripts/poll_meta_performance.py</string>
    <string>--run-id</string>
    <string>RUN_ID</string>
    <string>--action-type</string>
    <string>purchase</string>
    <string>--primary-window</string>
    <string>last_7d</string>
    <string>--comparison-window</string>
    <string>yesterday</string>
    <string>--min-spend</string>
    <string>50</string>
    <string>--winner-roas</string>
    <string>2</string>
    <string>--loser-roas</string>
    <string>1</string>
    <string>--winner-min-purchases</string>
    <string>2</string>
  </array>

  <key>WorkingDirectory</key>
  <string>/absolute/path/to/repo</string>

  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>7</integer>
    <key>Minute</key>
    <integer>15</integer>
  </dict>

  <key>StandardOutPath</key>
  <string>/tmp/meta-performance-loop.stdout.log</string>
  <key>StandardErrorPath</key>
  <string>/tmp/meta-performance-loop.stderr.log</string>
</dict>
</plist>
```

Before manually loading a plist, run the exact `ProgramArguments` command from
the configured working directory and confirm it writes:

- `outputs/meta-performance/latest.json`
- `outputs/meta-performance/latest.md`
- one new `history.jsonl` line
- one `performance.snapshot` lineage event per associated run

Do not use `KeepAlive`; recurrence should be bounded by
`StartCalendarInterval`.

## Foreground watch instead of a scheduler

For temporary observation in an attended terminal:

```bash
python3 skills/meta-performance-loop/scripts/poll_meta_performance.py \
  --run-id "<RUN_ID>" \
  --action-type purchase \
  --primary-window today \
  --comparison-window yesterday \
  --min-spend 50 \
  --winner-roas 2 \
  --loser-roas 1 \
  --winner-min-purchases 2 \
  --watch-iterations 6 \
  --interval-seconds 300
```

This performs six foreground polls and exits. It is not a daemon and has no
infinite mode. Stop it with Ctrl-C if needed; completed iterations remain
append-only.

## Manual verification after scheduling

After the first scheduled time:

1. Read the scheduler's stdout/stderr log.
2. Check the timestamp and `snapshot_id` in `latest.json`.
3. Confirm `history.jsonl` gained exactly one line.
4. Confirm the matching lineage run gained a `performance.snapshot` event.
5. Search reports for credential names only if troubleshooting; no token value
   should ever appear.
6. Confirm no ad status, budget, campaign, ad set, or asset changed in Meta.

If no new snapshot appears, run the same one-shot command interactively. Fix the
working directory, Python path, dotenv path, or token permissions. Do not loosen
the read-only contract or put credentials in scheduler metadata.

# VPS deployment

This operator-only installer uses the existing SSH alias `vps` with a pinned host
key. Run `./scripts/deploy/Setup.command` on macOS and enter sudo credentials in
Terminal. It verifies transferred files, installs a root-owned systemd service,
runs it once and enables a timer. The first approved release restarts the running
bot. This requires an existing healthy production Compose installation.

Every two minutes after completion the VPS checks the tip of public main.
Only the push run of the configured GitHub Actions workflow for that exact SHA
qualifies. Every job must succeed, including both named checks. A fork, PR,
manual run, skipped job, API error or changed tip cannot authorize a rollout.
An unavailable API delays deployment. Keep main write access restricted.
No SSH private key or production password is stored in GitHub.

The service builds from a disposable checkout, tests imports without networking,
and rechecks CI and main before switching. It preserves the server environment,
persistent data and database container. Model services update when their build
inputs change. The server source tree is not synchronized. Do not rebuild from
its stale checkout. Review any production Compose changes separately and update
the pinned digest on both ends before reinstalling. Existing collector startup
migrations still run. Keep migrations backward compatible.

The package layout requires the matching Compose file and deployment helper
on the host. Review the new Dockerfile paths and MiniLM command before
upgrading. A missing model digest forces a rebuild on the first rollout.

Startup requires the collector readiness log and a running container without
restarts. This does not test Telegram delivery. On startup failure the service
attempts to restore the prior Compose command and images and blocks that failed SHA. Database writes,
migrations and external effects are not rolled back. An interrupted switch leaves
a recovery marker for the next run. Check disk use and Docker build cache regularly.

Run on the VPS to inspect deployment:

```sh
systemctl list-timers chat-deploy.timer
sudo journalctl -u chat-deploy.service -n 30 --no-pager
sudo cat /var/lib/chat-deploy/current
```

Pause future deployments with `sudo systemctl disable --now chat-deploy.timer`.
Let any active oneshot finish. Prefer a corrective commit on main. To retry the
same SHA after correcting an operational failure, inspect the logs and failed
marker, then remove only `/var/lib/chat-deploy/failed` and start the service.
Re-enable with `sudo systemctl enable --now chat-deploy.timer`.

Run offline tests with `python3 -m unittest discover -s scripts/deploy`.

## Weekly public document refresh

After deployment, run `./scripts/deploy/Knowledge.command` on macOS and enter
sudo credentials in Terminal. Requires the existing paired VPS backup notifier,
deployed Compose configuration, Voyage key and token allowance. The installer
enables a persistent Sunday 05:30 Europe/Berlin timer and starts one refresh.
It can incur indexing charges. No budget or routing settings are changed.
New topics require their first successful vector sync before use.

Run `systemctl list-timers chat-knowledge.timer` and
`systemctl show chat-knowledge.service -p ActiveState -p Result -p ExecMainStatus`
on the VPS. A completed successful job is inactive with exit status 0.
Check `sudo journalctl -u chat-discovery.service -u chat-knowledge.service -u chat-knowledge-alert.service -n 30`
for failed downloads, timeouts or alert delivery errors. Partial imports also
trigger a private Telegram alert. A powered-off VPS cannot send an alert.
Use `sudo systemctl disable --now chat-knowledge.timer` to stop future runs.

The same job starts `chat-discovery.service` independently. Reinstall with
`Knowledge.command` after changing the host script or units. The first successful
scan of each listing is silent. Later new URLs are sent to the paired Telegram
recipient. Undelivered links are retried on the next run. Keep
`~/.local/state/chat-knowledge/catalogues.json` to preserve this history.
Check `systemctl show chat-discovery.service -p Result -p ExecMainStatus`.

Coverage is limited to links visible during weekly checks on ELSTER's form list,
BMF VAT letters, selected BA self-employment downloads, DRV and TK self-employment
listings, and the contents pages of 18 indexed statutes. Rotating pages can miss
short-lived entries. A new URL may represent a moved document. Review before
adding it. Only ELSTER EÜR uses automatic year-based URL expansion.

## Voyage budget alerts

After deploying the new bot, run `./scripts/deploy/Knowledge.command --voyage-only`
to replace the old timer with a systemd path unit. Both installation modes
watch for a signal after each Voyage request. The operator needs write access
to the ledger directory to claim signals. Reinstall when the shared
`budget_alerts.py`, host script or units change. The existing operator needs
read access to the VPS ledger, the numeric `VPS_VOYAGE_TOKEN_LIMIT` in
`.env.vps` and the paired backup notifier. No provider API calls are made.
An absent or zero cap disables notifications.

The monitor sends only the highest reached threshold (80%, 95%, 100%) and
aggregate token counts. A successful send updates
`~/.local/state/chat-knowledge/voyage-alerts.json` per cap. Failed sends retry
after five minutes, even without another request. There is no idle polling.
Check `systemctl is-active chat-voyage-alert.path` and
`systemctl show chat-voyage-alert.service -p Result -p ExecMainStatus`.
Use `sudo systemctl disable --now chat-voyage-alert.path` to stop alerts.

## Activity alerts

Run `./scripts/deploy/Knowledge.command --activity-only` before rolling out
the collector. This installs only the socket and its per-connection handler.
The full installer includes them too. It reuses the existing backup and
Voyage pairing in the operator account. No new bot, ID or Compose change
is needed. The setup command requires VPS sudo and an existing pairing.

Check `systemctl is-active chat-activity.socket`. The collector detects
`.vps-data/activity.sock` via its existing data mount at startup. Restart
the collector if it was already running when the socket was installed.
Only the root collector can connect to the root-owned mode 0600 socket.
Each warning starts an isolated handler as the paired operator. The handler
accepts numeric statistics only, suppresses the backup notifier's stdout
echo and confirms delivery over the socket. Failed sends can retry on the
next qualifying question. A lost acknowledgement can cause a duplicate.
No raw sender ID is queued on disk. To disable, run
`sudo systemctl disable --now chat-activity.socket` and restart the collector.

For an authorized live check after successful CI, use
`./scripts/deploy/Knowledge.command --activity-check "$(git rev-parse HEAD)"`.
This mode installs the same socket, starts the normal gated deploy service,
checks the active SHA and restarts only the bot if needed for socket discovery.
It then sends one explicitly labeled synthetic warning from the running container
to the existing private recipient. Confirmation means the Telegram API accepted
the message. It does not confirm that the recipient read it.

## Bot health

After the approved release passes CI, install with
`./scripts/deploy/Knowledge.command --health-only "$(git rev-parse HEAD)"`.
This mode checks the deployed SHA, enables the timer and runs a first check.
It uses the same operator and private Telegram pairing as backup alerts.
Inspect `systemctl is-active chat-health.timer` and
`cat /run/chat-bot-health.json`. To stop checks, use
`sudo systemctl disable --now chat-health.timer`.

Every minute the privileged preflight checks for one running production
bot, excluding one-off jobs. Inside the container it runs a read-only SQL
probe and sends a fixed synthetic phrase to Nym and MiniLM. It checks the
collector's last successful Telegram poll (including empty batches), storage
errors and delivery or generation workers older than 90 seconds. A quiet
group is healthy. Each Docker call has a timeout. No message text, raw
Docker output or user IDs are sent to the operator.

The unprivileged reporter groups failures after three consecutive bad
samples per component. It sends a new summary on changes and a recovery
notice after two successful checks of the affected components and a healthy
overall result. Unknown dependencies cannot clear an incident. Failed sends
retry on the next timer run while the condition persists. State persists in
`/var/lib/chat-health/incidents.json`. This does not test paid generation,
Telegram delivery to the group or a complete VPS outage. Keep the external
availability check independent of the host.

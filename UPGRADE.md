# Polish cards and reliable queue tracking

## Slash commands and explicit printer selection

Commands appear under `/` in the server owning the configured print channel.
The legacy `FORUM_CHANNEL_ID` variable accepts either a forum channel or a
regular server text channel with threads. No configuration change is needed.

- `/drukuj drukarka:<name/model from autocomplete> plik:<.gcode.3mf>`
- `/status drukarka:...`, `/kolejka drukarka:...`, `/drukarki`
- `/anuluj drukarka:... pozycja:...`
- `/plyta drukarka:...` (operators only, confirmation still required)
- `/pingbuddy`

The printer is mandatory for all device-specific commands. Autocomplete shows
real names and models from Bambuddy, storing the selected printer's stable ID.
Typed names/models are matched exactly, ignoring case; ambiguous models and
unknown devices are rejected instead of falling back to the configured printer.
The selected ID is used by AMS checks, queue submission/reconciliation, monitoring,
cancellation and plate confirmation. A deleted printer never causes retargeting.

Text commands remain available but now require the printer: `!print Bambi` plus
the attachment, `!status Bambi`, `!queue Bambi`, `!cancel Bambi 2`,
`!clearplate Bambi`. Names containing spaces should be quoted. Polish aliases work.

On startup the bot syncs its seven commands to that forum's guild only; no global
registration and no changes to commands belonging to other bots. Missing Discord
authorization prevents the deployment-ready marker; verify application-command
authorization and forum access if startup reports a sync failure.

Old requests/jobs without a printer ID are pinned to the previous `PRINTER_ID`
and labelled with its actual name/model. They are never silently moved. To change
a pending request's target, reject it and submit a new request with the right
printer. Only select a printer compatible with the sliced .gcode.3mf file.

Slash submissions attach the original file to the public request card, preserving
a durable source for URL refresh after the interaction token expires. This is
subject to the bot's Discord attachment limit; larger files can use the text path.
Command replies are private for slash invocations; the shared job card remains public.

## Behavior

- Optional notification relay: Bambuddy detects events (including prints started
  outside Discord), while this bot renders and sends the messages on the existing
  notification channel. This is a delivery replacement, not a second reimplementation
  of Bambuddy's printer/AMS/billing alarm detector. All original event flags, printer
  filters, quiet hours and digest settings are preserved by the cutover script.
  Bot submission cards and submitter replies remain in their original threads;
  the channel receives the general event announcements previously sent by webhook.
- The relay is disabled until a private `~/.config/bambuddy-discord-bot/notifications.json`
  exists (mode 0600). The task installer binds only `192.168.1.85:18085`, accepting
  the Bambuddy host `192.168.1.80` and local checks `192.168.1.85`, both with a separate
  bearer token. It does not change `.env`, firewalls, Docker or printer settings.
  HTTP stays inside the trusted LAN, like the existing Bambuddy API connection;
  do not expose this port publicly. Access logs are disabled to avoid leaking tokens.
- Incoming events are stored atomically in ignored `notification_outbox.json` before
  HTTP 202 acknowledgement. Retries of the same payload are deduplicated for seven
  days. Discord outages retain pending events and retry. Interrupted sends are
  reconciled against the last 100 bot-channel messages by a stable footer ID.
  This is not a strict exactly-once guarantee: very late retries or a message moving
  outside that history window can duplicate. It is also not an independent history
  backfill: events not delivered by Bambuddy during a receiver outage remain subject
  to Bambuddy's own delivery policy. Failed delivery is visible in its provider logs.
  The outbox is bounded; when full or unwritable, the receiver returns 503 rather
  than acknowledging and losing an event. Accepted snapshots are size-limited and
  attached directly; arbitrary image URLs are never fetched. Password/account events
  are refused and unneeded payload keys are discarded.
- `/kolejka` distinguishes bot submissions from `spoza bota · Bambuddy: <username>`.
  The active print also shows the user returned by `current-print-user`; missing
  identities remain unknown instead of mapping a system nickname to a Discord ping.
- New library uploads carry a `[Discord] ` filename prefix, visible in Bambuddy's
  queue as well as the shared `Discord` folder. The original filename remains on
  Discord cards. Existing library files are not renamed. This is a source label,
  not a forged `created_by_username`: native attribution requires a Bambuddy user
  associated with the API credentials and is not a queue-create payload field.
- Submissions explicitly set `insert_at_top=false`, `scheduled_time=null`, and
  `manual_start=false`: the UI's Queue behavior (append to the back), not ASAP
  priority insertion. Normal automatic scheduling remains enabled; no forced
  start or plate clearing. The UI may still label the unscheduled time as ASAP.
- `/kolejka` includes the estimated finish of the current print plus all pending
  jobs, accounting for future scheduled start times in the returned queue order.
  Times use Discord's local-time rendering. Estimates exclude cooling/plate
  handling and operator delays. Missing durations prevent an exact ETA; paused,
  staged, conditional or dynamically assigned jobs show work duration only.
- Cancellation cards and notifications show job ID, filename, printer and API
  completion timestamp. API `started_at` distinguishes pending cancellation from
  an already started job; missing legacy history is labelled unknown. The API
  does not identify the cancellation actor, so no claim of a particular person
  or exclusive WWW-versus-API origin is made. Old terminal messages are not resent.
- New uploads always enter the single root library folder `Discord` (created on
  first upload if absent). Names of Discord threads and printers no longer choose
  folders. Old pending requests without an uploaded file use the same inbox.
  Files already uploaded are reused in place, never moved or duplicated. Operators
  can move files manually later. Folder lookup fails closed on ambiguous roots;
  concurrent uploads within the bot cannot create duplicate inboxes.
- Cancellation and plate confirmations edit ephemeral messages via the interaction
  response API. A Discord confirmation failure after a successful Bambuddy request
  is logged separately and never presented as a failed API action or retried.
- `/kolejka` / `!queue` shows the selected printer's current print above pending
  jobs, including prints started outside the bot. Progress and approximate time
  remaining come from live printer telemetry; paused, offline, failed and unknown
  states are explicit. An empty pending queue does not hide an active print.
  Finished filenames are not mistaken for running jobs. Either API read can fail
  without hiding the other result. This is a snapshot, refreshed by calling the
  command again. Pending numbering for `/anuluj` is unchanged; active prints are
  never included in that numbering.
- AMS colors are shown as approximate Polish RGB-derived names, with HEX retained
  for precision (e.g. `czarny (#000000)`). The actual AMS color is shown first,
  followed by the requested file color. Color names do not affect matching,
  material checks, or confirmation fingerprints. `/status` and `!status` have
  direct command-execution regression tests.
- One persisted card per submission; approve/reject buttons survive restarts.
  Existing ✅/❌ reactions still work on pending requests.
- Rejection asks for a reason. Retry keeps the same card and uploaded library file.
- Queue task IDs, not filenames, identify prints. Only the queue's `completed`
  state means success; pause, offline, unknown and printer `FINISH` alone do not.
- Progress edits are throttled to once per minute. Terminal notifications mention
  the submitter once in normal operation; API/network errors retry on later polls.
  Like any separate JSON + Discord write, a crash immediately after a successful
  notification but before saving its flag can result in a duplicate notification.
- JSON files are replaced atomically. Corrupt state prevents startup instead of
  silently discarding approvals or history. Existing files are loaded compatibly.
- A queue POST intent is persisted before submission. Timeout/5xx/interruption
  never triggers another queue POST. "Sprawdź wynik" performs only GET requests
  and matches a unique new queue ID for that uploaded library file. Ambiguous or
  absent matches require operator investigation in Bambuddy; do not resubmit.
- AMS material must be verifiable. Different/unknown colors require explicit
  confirmation of the current mapping; if it changes, confirmation is requested
  again. Missing material or unreadable AMS blocks submission. External-spool
  workflows can still be managed manually in Bambuddy.
- New requests refresh signed attachment URLs from the source Discord message.
  Keep that message and attachment until upload succeeds. Old requests have only
  the original URL; if it expired, a fresh attachment is needed.
- Cancellation targets the chosen queue ID, rechecks ownership/status on click,
  and requires confirmation. Approver roles can cancel pending jobs.
- `!clearplate` retains the narrower original operator scope (SUPERUSER_IDS or
  APPROVER_ID), requires a physical plate check, and rejects running/paused/offline
  states. It can allow Bambuddy to start the next print; it is never automatic.
- No `.env` changes or new dependency. Existing runtime records acquire explicit
  printer metadata; their original IDs, decisions and queue state are retained.

## Verification

Run `python -m unittest -v test_bot test_printers test_status_colors test_queue test_actions_uploads test_queue_details test_notifications` with requirements installed. Tests mock all
external calls and use temporary state files; never run `bot.py` as a test with
the production token. Only one service instance may use these JSON registries.

## Deployment

The notification upgrade is two-stage: deploy the receiver first, then run the
task-specific `bot-notifications-switch.py` with the production venv as `silesian`.
It creates a disabled generic webhook copying the old Discord provider's choices,
sends a real test from Bambuddy, checks durable bot delivery, and asks the operator
to confirm seeing the test. Only then does it enable the replacement and disable
the old provider (without deleting its configuration). Unknown enabled alarm types
block cutover. Failure before confirmation leaves the old provider active; failures
during activation restore the old provider before disabling the replacement.
Roll back routing by enabling the original Discord provider first, then disabling
`Discord via bot`. Do not run old code-only rollback after cutover without restoring
the notification route. No historical alerts are replayed just because the relay starts.

The task-specific `deploy.py` outside the repository performs a clean-worktree
check, verifies the pinned target commit, checks that no print is running and
the queue is empty, stops only `bambuddy-bot.service`, snapshots code and JSON
state, switches Git branch, and starts the bot in a short maintenance window.
It waits for a fresh local readiness marker before enabling commands again.
It never copies, displays, commits or modifies `.env`, nor changes Docker/NAS.

The initial rollout refuses to interrupt active work. Existing pending approval
cards are restored without pings. Once deployed, submit a small real request at
an appropriate time to validate Discord permissions and the full print workflow.

If initial startup fails, the installer stops the new process and restores the
old code and JSON snapshots while commands were gated. It retains the snapshot
and reports the error. Do not blindly restore old JSON after users have resumed
work: that could lose new queue identities and approvals.

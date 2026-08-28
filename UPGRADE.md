# Polish cards and reliable queue tracking

This release preserves `!print`, `!queue`, `!cancel`, `!status`, `!printers`,
`!clearplate` and `!pingbuddy`. Polish aliases: `!drukuj`, `!kolejka`,
`!anuluj`, `!drukarki`. Slash commands are not introduced in this release.

## Behavior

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
- No `.env` changes, new dependency, Discord OAuth scope, or database migration.

## Verification

Run `python -m unittest -v test_bot` with requirements installed. Tests mock all
external calls and use temporary state files; never run `bot.py` as a test with
the production token. Only one service instance may use these JSON registries.

## Deployment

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

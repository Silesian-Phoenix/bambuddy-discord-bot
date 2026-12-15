# 🖨️ Bambuddy Discord Bot

A Discord bot that integrates a **Forum channel** with [Bambuddy](https://wiki.bambuddy.cool/) to manage a 3D print queue. Users submit `.gcode.3mf` files via a `!print` command. Superusers are queued immediately; everyone else requires approval from a designated approver. The bot sends notifications when prints start and finish.

---

## How It Works

1. A user runs `!print` inside a forum thread with a `.gcode.3mf` file attached.
2. **Superusers** → file is immediately uploaded to Bambuddy and added to the queue.
3. **Everyone else** → bot posts an approval request pinging the configured approver, who reacts ✅ to approve or ❌ to deny.
4. On approval: bot downloads the file, uploads it to the shared root `Discord` folder in Bambuddy, and queues it. The folder is created on first upload if missing; existing files are not moved.
5. The bot pings the submitter when their print **starts** and when it **finishes**.

---

## Prerequisites

- **Python 3.12+**
- A **Discord bot** with the following settings:
  - Permissions: `View Channels`, `Send Messages`, `Read Message History`, `Add Reactions`
  - **Privileged Gateway Intents:** `Message Content`, `Server Members`
- A running **[Bambuddy](https://github.com/maziggy/bambuddy)** instance with at least one printer configured
- A Bambuddy **API key** (Settings → API Keys & Webhooks)

---

## Discord Bot Setup

1. Go to [discord.com/developers/applications](https://discord.com/developers/applications) and create a new application.
2. Navigate to **Bot** and click **Add Bot**.
3. Under **Privileged Gateway Intents**, enable:
   - **Message Content Intent**
   - **Server Members Intent**
4. Under **OAuth2 → URL Generator**, select:
   - Scopes: `bot`
   - Bot Permissions: `View Channels`, `Send Messages`, `Read Message History`, `Add Reactions`
5. Use the generated URL to invite the bot to your server.
6. Copy your bot **Token** for `.env`.

---

## Installation

```bash
git clone <this-repo>
cd bambuddy-discord-bot

pip install -r requirements.txt

cp .env.example .env
# Edit .env with your values

python bot.py
```

### Running in the background (Linux/macOS)

Using `screen`:
```bash
screen -S bambuddy-bot
python bot.py
# Detach: Ctrl+A then D  |  Reattach: screen -r bambuddy-bot
```

Using `nohup`:
```bash
nohup python bot.py > bot.log 2>&1 &
```

### Auto-start on boot (Linux systemd)

Create `/etc/systemd/system/bambuddy-bot.service`:
```ini
[Unit]
Description=Bambuddy Discord Bot
After=network.target

[Service]
WorkingDirectory=/path/to/bambuddy-discord-bot
ExecStart=/usr/bin/python3 /path/to/bambuddy-discord-bot/bot.py
Restart=always
RestartSec=10
EnvironmentFile=/path/to/bambuddy-discord-bot/.env

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable bambuddy-bot
sudo systemctl start bambuddy-bot
sudo journalctl -u bambuddy-bot -f
```

### Windows

Run directly or set up a Task Scheduler task pointing to `python bot.py`.

---

## Configuration (`.env`)

| Variable | Required | Default | Description |
|---|---|---|---|
| `DISCORD_TOKEN` | ✅ | — | Your Discord bot token |
| `FORUM_CHANNEL_ID` | ✅ | — | ID of the Forum channel to watch |
| `BAMBUDDY_URL` | ✅ | — | Base URL of your Bambuddy instance (e.g. `http://192.168.1.100:8080`) |
| `BAMBUDDY_API_KEY` | ✅ | — | API key from Bambuddy Settings |
| `PRINTER_ID` | ✅ | — | Bambuddy printer ID (use `!printers` to find it) |
| `SUPERUSER_IDS` | ✅ | — | Comma-separated Discord user IDs that can print without approval |
| `APPROVER_ID` | ✅ | — | Discord user ID of the person who approves/denies print requests |
| `ALLOWED_ROLE_IDS` | ❌ | everyone | Comma-separated role IDs allowed to submit (blank = everyone) |
| `MAX_FILE_SIZE_MB` | ❌ | `250` | Max accepted file size in MB |
| `POLL_INTERVAL_SECONDS` | ❌ | `30` | How often (seconds) to poll Bambuddy for print start/finish events |

**Finding IDs:** Enable Developer Mode in Discord (Settings → Advanced), then right-click any user/channel and choose **Copy ID**.

---

## Authorization

The bot has three access tiers:

| Tier | Who | Behaviour |
|---|---|---|
| **Blocked** | Anyone without a role in `ALLOWED_ROLE_IDS` (if set) | `!print` is rejected |
| **Regular user** | Everyone else | `!print` triggers an approval request |
| **Superuser** | User ID in `SUPERUSER_IDS` | `!print` queues immediately |
| **Approver** | User ID matching `APPROVER_ID` | Approves/denies requests; can also `!clearplate` and `!cancel` any job |

---

## Bot Commands

All commands use the `!` prefix.

| Command | Who can use | Description |
|---|---|---|
| `!print` | All allowed users | Attach a `.gcode.3mf` to queue or request approval |
| `!queue` | Everyone | Show the current print queue with submitter names |
| `!cancel <pos>` | Owner of the job, superusers, approver | Cancel a queued job by its position number |
| `!status` | Everyone | Show printer state, progress, layer, and time remaining |
| `!printers` | Everyone | List all printers configured in Bambuddy |
| `!clearplate` | Superusers, approver | Send the clear-plate command to the printer |
| `!pingbuddy` | Everyone | Check if Bambuddy is reachable |

---

## Forum Channel Workflow

1. Create a **Forum** channel in your Discord server and set `FORUM_CHANNEL_ID` to its ID.
2. Users open a thread describing their print, attach their `.gcode.3mf`, and send `!print`.
3. **Katalogi:** bot wrzuca plik do katalogu w katalogu głównym biblioteki Bambuddy nazwanego loginem autora (np. `mnowak`). Login bierze z zarejestrowanego klucza (`/klucz_api`) albo z powiązania (`/powiaz`). Gdy katalogu nie ma, bot go tworzy. Osoby bez powiązania trafiają do wspólnego katalogu `Discord`. Plik dostaje nazwę opisaną w **Nazwy plików** poniżej (zgłoszenia sprzed zmiany zachowują prefiks `[Discord] `). Nazwa jest wysyłana dosłownie, bez kodowania `%XX`. Move files manually later if needed. Queue submissions append at the back; they do not receive ASAP priority.
4. The submitter is pinged when their print starts and again when it finishes (or errors).

---

## Nazwy plików (wymagany schemat)

Bot przyjmuje tylko pliki nazwane według schematu:

```
{MODEL}_{NazwaPliku}_{TWORZYWO}.gcode.3mf      np. P1S_UchwytKameryV2_PETG.gcode.3mf
```

- **MODEL**: `H2S`, `P1S`, `A1`, `X1C`. Musi się zgadzać z drukarką wybraną w `/drukuj`.
- **NazwaPliku**: dowolne słowa. Bot składa je w PascalCase (`uchwyt_kamery v2` → `UchwytKameryV2`), usuwa polskie znaki i inne znaki spoza ASCII. Limit 40 znaków po normalizacji.
- **TWORZYWO**: `PLA`, `PETG`, `ABS`, `ASA`, `TPU`, `PLACF`, `PETGCF` (myślnik jest usuwany: `PLA-CF` → `PLACF`). Musi się zgadzać z filamentem zapisanym w pliku (`Metadata/slice_info.config`). Kilka różnych tworzyw w jednym pliku jest odrzucane. Kilka kolorów tego samego tworzywa jest dozwolone.

Do nazwy w Bambuddy bot dokleja nick autora z serwera Discord (bez spacji, emoji i polskich znaków, maks. 30 znaków; awaryjnie nazwę użytkownika):
`P1S_UchwytKameryV2_PETG_MichalNowak.gcode.3mf`. Niezgodny plik bot odrzuca i podaje powód oraz wzór poprawnej nazwy.
Logika jest w `filename_policy.py`, a listy `MODELS` i `MATERIALS` są na początku pliku.

## Autorstwo w Bambuddy: klucze API członków

Bambuddy zapisuje jako autora pliku i zadania właściciela klucza API. Dlatego:

- **Konto serwisowe:** `BAMBUDDY_API_KEY` w `.env` powinien należeć do osobnego konta Bambuddy (np. `discord-bot`), a nie do osoby. Uprawnienia klucza: Read Status, Add to queue, Manage library i Control Printer (zwalnianie stołu, anulowanie).
- **Klucz członka:** każdy członek tworzy klucz na swoim koncie Bambuddy (Ustawienia → API Keys, opcje „Add to queue” i „Manage library”) i rejestruje go w bocie komendą `/klucz_api` (odpowiedź jest prywatna). Bot sprawdza przez `/auth/me`, że klucz należy do konta powiązanego z tą osobą (`/powiaz`) i ma `library:upload` oraz `queue:create`.
- Zgłoszenie osoby z kluczem bot wysyła jej kluczem, więc w Bambuddy jest ona autorem. Pozostałe zgłoszenia idą przez konto serwisowe. Nick w nazwie pliku pozwala wtedy ustalić autora.
- `/klucz_api_usun` usuwa własny klucz, a `/klucze_api` (administrator) pokazuje, kto go zarejestrował (bez kluczy).
- Klucze leżą w `user_api_keys.json` (tryb 0600, poza Git). Grupy członków w Bambuddy potrzebują `api_keys:create`, żeby mogli utworzyć klucz.

## File Structure

```
bot.py                  Entry point — logging, bot setup, load extensions
config.py               All env vars and constants
bambuddy_client.py      Async wrapper for the Bambuddy REST API
job_registry.py         Persists active print jobs to jobs.json
approval_registry.py    Persists pending approval requests to approvals.json
print_job.py            Shared upload → queue → notify pipeline
utils.py                Pure helpers (sanitize, format, download, auth checks)
cogs/
  submission.py         !print command (immediate or approval path)
  approvals.py          Reaction handler for ✅/❌ approval messages
  commands.py           !queue, !cancel, !status, !printers, !clearplate, !pingbuddy
  monitor.py            Background poll loop — print start/finish notifications
```

---

## Independent printer notifications (current)

`cogs.printer_notifications` independently reads Bambuddy REST API for **all
readable printers**, including prints started outside Discord. No webhook provider,
administrator login, MQTT connection, or change to Bambuddy is required. The old
receiver extension is no longer loaded (port 18085 is not opened by this version).
Do not use the old `bot-notifications-switch.py` helper with this version.

Supported: print start, successful completion, cancellation/abort, failed print,
new HMS errors, and printer offline/online. There is **no AMS-management/drying
notifier**. A print outcome comes from `/print-log/`, not a guessed FINISH/FAILED
telemetry transition. Unknown authors are explicitly unknown. `/powiadomienia`
shows API-read health, pending messages and recent delivered-message count.

Cards use a colored status title, printer/file, duration/estimate, filament usage
when reported, Bambuddy username and an inline photo. Finish photos are downloaded
through authenticated API and checked against archive run start time and completion
time (photo filenames on this installation use Europe/Warsaw). If unavailable,
recent events may get a clearly labeled **current** camera snapshot; photos are
best-effort, max 2 MB and at most one live capture per printer per 30 seconds.
No camera stream or lights are controlled. Missing photo never blocks text.

Notification cards use short photo labels (`Zdjęcie bieżące`, `Zdjęcie archiwalne`
or `Bez zdjęcia`) and bold field labels. A local `user_mappings.json` file maps a
Bambuddy login to a stable Discord user ID. The bot reloads valid file changes
without a restart and uses the identity in notifications and `/kolejka`. Printer
notifications ping only the mapped Discord user; role and `@everyone` mentions
remain disabled. Example:

```json
{
  "ajalowiecki": "123456789012345678"
}
```

Administrators with Discord's **Manage Server** permission can manage the same
file using `/powiaz konto_bambuddy osoba`, `/rozlacz konto_bambuddy` and
`/powiazania`. The mapping changes display only; it grants no approval, queue or
printer-control permissions. The file is local runtime state, ignored by Git and
must not be replaced with a symlink. Invalid manual JSON is ignored for delivery:
notifications retain the Bambuddy login and a sanitized warning is written to the
service log.

Polling waits 15 seconds after each pass; request/delivery time can add latency.
Offline/online requires two successful API samples with changed `connected` value.
An API timeout is **not** evidence that a printer is offline. First startup creates
a quiet baseline: existing prints/old errors do not generate a notification flood.
New history entries recover missed completions/cancellations and short prints.
Transient errors/connectivity changes entirely between polls cannot be recovered.
The history must remain available in Bambuddy; catch-up is bounded to 25,000 rows
per pass and reports an error rather than silently skipping an overflow.

`printer_notifications.json` contains atomic detector state and the durable outbox,
is ignored by Git, and survives restart. Pending sends retry; interrupted sends
search the last 100 Discord messages for a stable marker before resending. This
reduces duplicate delivery but is not a strict exactly-once guarantee after a long
outage or deletion of Discord messages. Sent records are retained for seven days.
Do not remove/reset this state as a troubleshooting shortcut.

The previous native Discord provider is **not modified** by deployment. Both may
post until the operator disables the old provider after verifying a real event.
Existing bot request cards/owner pings remain in their own threads; general printer
notifications go to the configured channel (`FORUM_CHANNEL_ID`, a text channel on
this installation). Deploying to an actual Forum channel requires a text destination.

## Troubleshooting

**API access and `/plyta`**

The bot already uses Bambuddy's REST API with `X-API-Key`. Plate-clear needs
`can_control_printer`, status needs `can_read_status`, and queue writes need
`can_queue`. Also check the key owner's permissions and printer restrictions.
HTTP 401/403 now report authentication/permission errors without printing secrets;
timeouts and other uncertain results are never automatically retried. Do not test
plate-clear on a running printer: acknowledgement may release the next queued job.

Notification-provider administration is not used by the independent notifier.
The existing key needs status/history read access and camera access for photos.
HTTP LAN transport is not encrypted; use a trusted network or configure HTTPS.

**`!print` does nothing / bot doesn't respond**
- Confirm you're using the command inside a Forum thread, not a regular channel.
- Make sure **Message Content Intent** is enabled on the bot in the Developer Portal.

**Approval request posted but reactions don't work**
- Confirm `APPROVER_ID` matches the exact Discord user ID of the approver.
- The bot must have `Add Reactions` permission in the forum.

**Upload fails with HTTP 401**
- `BAMBUDDY_API_KEY` is wrong or disabled. Regenerate it in Bambuddy Settings.

**Print start/finish notifications not firing**
- Check bot logs for the `Polled printer status: state=..., current_print=...` line.
- Bambuddy's printer state when printing is `running` (not `printing`).
- Filename matching strips all extensions, so `myfile` matches `myfile.gcode.3mf`.

**`PRINTER_ID` not found**
- Run `!printers` in Discord, or check the Bambuddy dashboard URL when viewing a printer.

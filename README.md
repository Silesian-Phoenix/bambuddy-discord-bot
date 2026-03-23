# 🖨️ Bambuddy Discord Bot

A Discord bot that monitors a **Forum channel** for `.gcode.3mf` uploads and automatically queues them for printing via the [Bambuddy](https://wiki.bambuddy.cool/) REST API.

---

## How It Works

1. A user creates a new **Forum post** (or replies in an existing thread) with a `.gcode.3mf` file attached.
2. The bot downloads the file, uploads it to your Bambuddy instance, and adds it to the print queue.
3. The bot replies in the thread with a status embed showing queue position and printer state.

---

## Prerequisites

- **Python 3.12+** (or Docker)
- A **Discord bot** with the following permissions:
  - `Read Messages / View Channels`
  - `Send Messages`
  - `Read Message History`
  - `Attach Files`
  - **Gateway Intents:** `Message Content`, `Guilds`
- A running **[Bambuddy](https://github.com/maziggy/bambuddy)** instance with at least one printer configured
- A Bambuddy **API key** (Settings → API Keys & Webhooks)

---

## Discord Bot Setup

1. Go to [discord.com/developers/applications](https://discord.com/developers/applications) and create a new application.
2. Navigate to **Bot** and click **Add Bot**.
3. Under **Privileged Gateway Intents**, enable:
   - **Message Content Intent**
   - **Server Members Intent** (needed for role checks)
4. Under **OAuth2 → URL Generator**, select:
   - Scopes: `bot`, `applications.commands`
   - Bot Permissions: `View Channels`, `Send Messages`, `Read Message History`
5. Use the generated URL to invite the bot to your server.
6. Copy your bot **Token** — you'll need it for `.env`.

---

## Installation

```bash
git clone <this-repo>
cd bambuddy-discord-bot

pip install -r requirements.txt

cp .env.example .env
# Edit .env with your values
nano .env   # or open in any text editor

python bot.py
```

### Running in the background (Linux/macOS)

Using `screen` (simplest):
```bash
screen -S bambuddy-bot
python bot.py
# Detach with Ctrl+A then D
# Reattach with: screen -r bambuddy-bot
```

Using `nohup`:
```bash
nohup python bot.py > bot.log 2>&1 &
echo "PID: $!"   # save this to kill it later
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

Then enable and start it:
```bash
sudo systemctl daemon-reload
sudo systemctl enable bambuddy-bot
sudo systemctl start bambuddy-bot
sudo journalctl -u bambuddy-bot -f   # view logs
```

### Windows

Run directly:
```bat
python bot.py
```

Or set it up as a Task Scheduler task pointing to `python bot.py` in the project folder.

---

## Configuration (`.env`)

| Variable | Required | Description |
|---|---|---|
| `DISCORD_TOKEN` | ✅ | Your Discord bot token |
| `FORUM_CHANNEL_ID` | ✅ | ID of the Forum channel to monitor |
| `BAMBUDDY_URL` | ✅ | Base URL of your Bambuddy instance (e.g. `http://192.168.1.100:8080`) |
| `BAMBUDDY_API_KEY` | ✅ | API key from Bambuddy Settings |
| `PRINTER_ID` | ✅ | Bambuddy printer ID (use `!printers` to find it) |
| `ALLOWED_ROLE_IDS` | ❌ | Comma-separated role IDs allowed to submit (blank = everyone) |
| `MAX_FILE_SIZE_MB` | ❌ | Max file size in MB (default: 250) |

**Finding your `FORUM_CHANNEL_ID`:** Enable Developer Mode in Discord (Settings → Advanced), then right-click the Forum channel and choose **Copy Channel ID**.

**Finding your `PRINTER_ID`:** After starting the bot, run `!printers` in any channel it can see, or check your Bambuddy dashboard URL when viewing a printer.

---

## Bot Commands

All commands use the `!` prefix by default.

| Command | Description |
|---|---|
| `!queue` | Show the current print queue |
| `!status` | Show current printer state, progress, and time remaining |
| `!printers` | List all printers configured in Bambuddy |
| `!pingbuddy` | Check if Bambuddy is reachable |

---

## Forum Channel Workflow

1. Set up a **Forum** channel in your Discord server (Channel Type → Forum).
2. Optionally add tags like `Pending`, `Printing`, `Done` for organization.
3. Tell users to create a new post with their `.gcode.3mf` attached.
4. The bot will automatically reply in the thread with the queue status.

> **Tip:** Users can attach multiple `.gcode.3mf` files — the bot processes the first one. For multiple files, post separate threads.

---

## Troubleshooting

**Bot doesn't respond to file uploads**
- Confirm `FORUM_CHANNEL_ID` matches the Forum channel (not a regular text channel).
- Make sure **Message Content Intent** is enabled on the bot in the Developer Portal.
- Check that the bot has permission to view and send messages in the forum.

**Upload fails with HTTP 401**
- Your `BAMBUDDY_API_KEY` is wrong or the key is disabled. Regenerate it in Bambuddy Settings.

**Upload fails with HTTP 404 on `/api/files`**
- Some Bambuddy versions may expose a different upload endpoint. Check your Bambuddy version and the interactive API browser at `http://<your-bambuddy>/docs`.

**`PRINTER_ID` not found**
- Run `!printers` in Discord, or check the Bambuddy web UI. The ID is shown in the dashboard URL when you click a printer.

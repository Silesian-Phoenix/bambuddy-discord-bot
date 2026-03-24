"""
Discord Bot → Bambuddy Print Queue
-----------------------------------
Monitors a Discord Forum channel for posts containing .gcode.3mf attachments,
uploads the file to your Bambuddy instance, and queues the print automatically.

Requirements:
    pip install discord.py aiohttp aiofiles python-dotenv

Setup:
    1. Copy .env.example to .env and fill in your values.
    2. Run: python bot.py
"""

import os
import re
import asyncio
import logging
import aiohttp
import aiofiles
import discord
from discord.ext import commands
from dotenv import load_dotenv
from pathlib import Path
import tempfile

# ─── Logging ────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("bambuddy-bot")

# ─── Config ─────────────────────────────────────────────────────────────────
load_dotenv()

DISCORD_TOKEN   = os.getenv("DISCORD_TOKEN", "")
FORUM_CHANNEL_ID = int(os.getenv("FORUM_CHANNEL_ID", "0"))   # The forum channel ID

BAMBUDDY_URL    = os.getenv("BAMBUDDY_URL", "http://localhost:8080")  # e.g. http://192.168.1.100:8080
BAMBUDDY_API_KEY = os.getenv("BAMBUDDY_API_KEY", "")
PRINTER_ID      = os.getenv("PRINTER_ID", "")   # Bambuddy printer ID to queue jobs on

# Optional: restrict submissions to specific role IDs (comma-separated)
ALLOWED_ROLE_IDS_RAW = os.getenv("ALLOWED_ROLE_IDS", "")
ALLOWED_ROLE_IDS = (
    {int(r.strip()) for r in ALLOWED_ROLE_IDS_RAW.split(",") if r.strip()}
    if ALLOWED_ROLE_IDS_RAW else set()
)

MAX_FILE_SIZE_MB = float(os.getenv("MAX_FILE_SIZE_MB", "250"))

# ─── Bambuddy API Client ─────────────────────────────────────────────────────

class BambuddyClient:
    """Thin async wrapper around the Bambuddy REST API."""

    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "X-API-Key": api_key,
            "Accept": "application/json",
        }

    def _url(self, path: str) -> str:
        return f"{self.base_url}/api/v1{path}"

    async def get_printers(self) -> list[dict]:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(self._url("/printers/")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_printer_status(self, printer_id: str) -> dict:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(self._url(f"/printers/{printer_id}/status")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def list_folders(self) -> list[dict]:
        """List all folders in Bambuddy's file library."""
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(self._url("/library/folders/")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def create_folder(self, name: str) -> dict:
        """Create a folder in Bambuddy's file library and return it."""
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(self._url("/library/folders/"), json={"name": name}) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_or_create_folder(self, name: str) -> str:
        """Return the folder ID for *name*, creating it if it doesn't exist."""
        folders = await self.list_folders()
        for folder in folders:
            if folder.get("name", "").lower() == name.lower():
                return str(folder.get("id") or folder.get("folder_id"))
        created = await self.create_folder(name)
        return str(created.get("id") or created.get("folder_id"))

    async def upload_file(self, file_path: str, filename: str, folder_id: str | None = None) -> dict:
        """Upload a .gcode.3mf file to Bambuddy's file manager."""
        url = self._url("/library/files")
        if folder_id:
            url += f"?folder_id={folder_id}"
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with aiofiles.open(file_path, "rb") as f:
                data = aiohttp.FormData()
                data.add_field(
                    "file",
                    await f.read(),
                    filename=filename,
                    content_type="application/octet-stream",
                )
                async with session.post(url, data=data) as resp:
                    resp.raise_for_status()
                    return await resp.json()

    async def add_to_queue(self, printer_id: str, file_id: str, filename: str) -> dict:
        """Add an uploaded file to the print queue for a printer."""
        payload = {
            "printer_id": printer_id,
            "library_file_id": file_id,
            #"filename": filename,
        }
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(self._url("/queue/"), json=payload) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_queue(self, printer_id: str | None = None) -> list[dict]:
        url = self._url("/queue/")
        if printer_id:
            url += f"?printer_id={printer_id}"
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(url) as resp:
                resp.raise_for_status()
                return await resp.json()


# ─── Bot Setup ───────────────────────────────────────────────────────────────

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)
bambuddy = BambuddyClient(BAMBUDDY_URL, BAMBUDDY_API_KEY)


# ─── Helpers ─────────────────────────────────────────────────────────────────

def member_is_allowed(member: discord.Member) -> bool:
    """Return True if the member can submit prints (role check or open to all)."""
    if not ALLOWED_ROLE_IDS:
        return True  # No restriction configured → everyone can submit
    return bool(ALLOWED_ROLE_IDS.intersection({r.id for r in member.roles}))


def is_gcode_3mf(attachment: discord.Attachment) -> bool:
    return attachment.filename.lower().endswith(".gcode.3mf")


async def download_attachment(attachment: discord.Attachment, dest: str) -> None:
    """Stream-download a Discord attachment to a local path."""
    async with aiohttp.ClientSession() as session:
        async with session.get(attachment.url) as resp:
            resp.raise_for_status()
            async with aiofiles.open(dest, "wb") as f:
                async for chunk in resp.content.iter_chunked(1024 * 64):
                    await f.write(chunk)


def sanitize_folder_name(name: str) -> str:
    """Strip characters that are invalid in folder names and truncate."""
    name = re.sub(r'[\\/:*?"<>|]', "", name).strip()
    return name[:100] or "Untitled"


def format_queue_position(position: int) -> str:
    suffixes = {1: "st", 2: "nd", 3: "rd"}
    return f"{position}{suffixes.get(position % 10 if position % 100 not in (11, 12, 13) else 0, 'th')}"


def printer_state_emoji(state: str) -> str:
    state = (state or "").lower()
    return {
        "idle": "🟢",
        "printing": "🟡",
        "paused": "🟠",
        "error": "🔴",
        "offline": "⚫",
        "finish": "✅",
    }.get(state, "⚪")


# ─── Core Logic ──────────────────────────────────────────────────────────────

async def process_print_submission(thread: discord.Thread, message: discord.Message):
    """
    Process a forum thread post that contains a .gcode.3mf file.
    Downloads → uploads to Bambuddy → queues → replies with status.
    """
    member = message.author
    if isinstance(member, discord.User):
        # In DMs/previews we might only have a User, fetch Member for role check
        try:
            guild = thread.guild
            member = await guild.fetch_member(message.author.id)
        except discord.NotFound:
            pass

    # Role check
    if not member_is_allowed(member):
        await thread.send(
            embed=discord.Embed(
                title="❌ Not Authorized",
                description="You don't have the required role to submit print jobs.",
                color=discord.Color.red(),
            )
        )
        return

    # Find the first valid attachment
    gcode_attachments = [a for a in message.attachments if is_gcode_3mf(a)]
    if not gcode_attachments:
        return  # Ignore posts without valid files

    attachment = gcode_attachments[0]
    filename = attachment.filename

    # File size guard
    size_mb = attachment.size / (1024 * 1024)
    if size_mb > MAX_FILE_SIZE_MB:
        await thread.send(
            embed=discord.Embed(
                title="❌ File Too Large",
                description=f"`{filename}` is **{size_mb:.1f} MB** — the limit is **{MAX_FILE_SIZE_MB:.0f} MB**.",
                color=discord.Color.red(),
            )
        )
        return

    # Acknowledge receipt
    status_msg = await thread.send(
        embed=discord.Embed(
            title="⏳ Processing Print Job",
            description=f"Downloading `{filename}`…",
            color=discord.Color.blurple(),
        )
    )

    async def update_status(desc: str, title: str = "⏳ Processing Print Job", color=discord.Color.blurple()):
        await status_msg.edit(embed=discord.Embed(title=title, description=desc, color=color))

    with tempfile.TemporaryDirectory() as tmpdir:
        local_path = str(Path(tmpdir) / filename)

        # 1 — Download
        try:
            await download_attachment(attachment, local_path)
            log.info("Downloaded %s (%.1f MB)", filename, size_mb)
        except Exception as e:
            log.exception("Download failed: %s", e)
            await update_status(f"Failed to download `{filename}`:\n```{e}```", "❌ Download Failed", discord.Color.red())
            return

        folder_name = sanitize_folder_name(thread.name)
        await update_status(f"Uploading `{filename}` to Bambuddy (folder: `{folder_name}`)…")

        # 2 — Resolve or create the destination folder, then upload
        try:
            folder_id = await bambuddy.get_or_create_folder(folder_name)
            log.info("Using folder '%s' (id=%s)", folder_name, folder_id)
            upload_result = await bambuddy.upload_file(local_path, filename, folder_id=folder_id)
            file_id = upload_result.get("id") or upload_result.get("file_id")
            log.info("Uploaded %s → file_id=%s", filename, file_id)
        except aiohttp.ClientResponseError as e:
            log.exception("Upload failed: %s", e)
            await update_status(
                f"Bambuddy rejected the upload (HTTP {e.status}).\n```{e.message}```",
                "❌ Upload Failed", discord.Color.red()
            )
            return
        except Exception as e:
            log.exception("Upload failed: %s", e)
            await update_status(f"Upload error:\n```{e}```", "❌ Upload Failed", discord.Color.red())
            return

    await update_status(f"Adding `{filename}` to print queue…")

    # 3 — Get printer status
    try:
        printer_status = await bambuddy.get_printer_status(PRINTER_ID)
        state = printer_status.get("state", "unknown")
    except Exception:
        state = "unknown"

    # 4 — Add to queue
    try:
        queue_result = await bambuddy.add_to_queue(PRINTER_ID, file_id, filename)
        log.info("Queued %s for printer %s", filename, PRINTER_ID)
    except aiohttp.ClientResponseError as e:
        log.exception("Queue failed: %s", e)
        await update_status(
            f"Could not add to queue (HTTP {e.status}).\n```{e.message}```",
            "❌ Queue Failed", discord.Color.red()
        )
        return
    except Exception as e:
        log.exception("Queue failed: %s", e)
        await update_status(f"Queue error:\n```{e}```", "❌ Queue Failed", discord.Color.red())
        return

    # 5 — Get queue position
    try:
        queue = await bambuddy.get_queue(PRINTER_ID)
        position = next(
            (i + 1 for i, item in enumerate(queue) if item.get("file_id") == file_id),
            len(queue),
        )
    except Exception:
        position = None

    # 6 — Success embed
    embed = discord.Embed(
        title="✅ Print Job Queued!",
        color=discord.Color.green(),
    )
    embed.add_field(name="File", value=f"`{filename}`", inline=False)
    embed.add_field(name="Folder", value=f"`{folder_name}`", inline=False)
    embed.add_field(name="Submitted by", value=message.author.mention, inline=True)
    embed.add_field(name="Printer Status", value=f"{printer_state_emoji(state)} {state.capitalize()}", inline=True)
    if position is not None:
        embed.add_field(name="Queue Position", value=format_queue_position(position), inline=True)
    embed.add_field(name="File Size", value=f"{size_mb:.2f} MB", inline=True)
    embed.set_footer(text=f"Bambuddy • {BAMBUDDY_URL}")

    await status_msg.edit(embed=embed)
    log.info("Successfully queued %s for %s", filename, message.author)


# ─── Events ──────────────────────────────────────────────────────────────────

@bot.event
async def on_ready():
    log.info("Logged in as %s (ID: %s)", bot.user, bot.user.id)
    log.info("Watching forum channel ID: %s", FORUM_CHANNEL_ID)
    log.info("Bambuddy: %s  |  Printer ID: %s", BAMBUDDY_URL, PRINTER_ID)
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching,
            name="for .gcode.3mf uploads"
        )
    )


@bot.event
async def on_thread_create(thread: discord.Thread):
    """Fired when a new thread is created in a Forum channel."""
    if thread.parent_id != FORUM_CHANNEL_ID:
        return

    # Wait briefly so the first message is available
    await asyncio.sleep(1.5)

    try:
        # The starter message is the first message in the thread
        starter_msg = await thread.fetch_message(thread.id)
    except discord.NotFound:
        # Some forum threads may surface differently; iterate recent messages
        async for msg in thread.history(limit=5, oldest_first=True):
            if msg.attachments:
                starter_msg = msg
                break
        else:
            return

    if any(is_gcode_3mf(a) for a in starter_msg.attachments):
        await process_print_submission(thread, starter_msg)


@bot.event
async def on_message(message: discord.Message):
    """Also handle follow-up messages inside forum threads (re-uploads, etc.)."""
    await bot.process_commands(message)

    if message.author.bot:
        return

    # Only care about messages inside threads
    if not isinstance(message.channel, discord.Thread):
        return

    thread: discord.Thread = message.channel
    if thread.parent_id != FORUM_CHANNEL_ID:
        return

    # Skip the starter message (handled by on_thread_create)
    if message.id == thread.id:
        return

    if any(is_gcode_3mf(a) for a in message.attachments):
        await process_print_submission(thread, message)


# ─── Commands ────────────────────────────────────────────────────────────────

@bot.command(name="queue", help="Show the current print queue.")
async def show_queue(ctx: commands.Context):
    try:
        queue = await bambuddy.get_queue(PRINTER_ID)
    except Exception as e:
        await ctx.send(f"❌ Could not fetch queue: `{e}`")
        return

    if not queue:
        await ctx.send(embed=discord.Embed(
            title="🖨️ Print Queue",
            description="The queue is empty! Submit a `.gcode.3mf` file to get started.",
            color=discord.Color.blurple(),
        ))
        return

    lines = []
    for i, item in enumerate(queue, 1):
        name = item.get("library_file_name", item.get("name", "Unknown"))
        lines.append(f"**{i}.** `{name}`")

    embed = discord.Embed(
        title=f"🖨️ Print Queue ({len(queue)} job{'s' if len(queue) != 1 else ''})",
        description="\n".join(lines),
        color=discord.Color.blurple(),
    )
    await ctx.send(embed=embed)


@bot.command(name="status", help="Show the current printer status.")
async def printer_status(ctx: commands.Context):
    try:
        status = await bambuddy.get_printer_status(PRINTER_ID)
    except Exception as e:
        await ctx.send(f"❌ Could not fetch printer status: `{e}`")
        return

    state = status.get("state", "unknown")
    embed = discord.Embed(
        title="🖨️ Printer Status",
        color=discord.Color.green() if state == "idle" else discord.Color.orange(),
    )
    embed.add_field(name="State", value=f"{printer_state_emoji(state)} {state.capitalize()}", inline=True)

    if filename := status.get("current_print"):
        embed.add_field(name="Current Print", value=f"`{filename}`", inline=True)

    if progress := status.get("progress"):
        embed.add_field(name="Progress", value=f"{progress}%", inline=True)

    if layer := status.get("layer_num"):
        total = status.get("total_layers", "?")
        embed.add_field(name="Layer", value=f"{layer} / {total}", inline=True)

    if remaining := status.get("remaining_time"):
        h, m = divmod(int(remaining), 60)
        embed.add_field(name="Time Remaining", value=f"{h}h {m}m", inline=True)

    embed.set_footer(text=f"Bambuddy • {BAMBUDDY_URL}")
    await ctx.send(embed=embed)


@bot.command(name="printers", help="List all printers in Bambuddy.")
async def list_printers(ctx: commands.Context):
    try:
        printers = await bambuddy.get_printers()
    except Exception as e:
        await ctx.send(f"❌ Could not fetch printers: `{e}`")
        return

    if not printers:
        await ctx.send("No printers found in Bambuddy.")
        return

    lines = []
    for p in printers:
        pid = p.get("id", "?")
        name = p.get("name", "Unnamed")
        model = p.get("model", "")
        mark = "⭐ " if str(pid) == str(PRINTER_ID) else ""
        lines.append(f"{mark}**{name}** `id={pid}` {model}")

    embed = discord.Embed(
        title=f"🖨️ Printers ({len(printers)})",
        description="\n".join(lines),
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="⭐ = currently configured printer")
    await ctx.send(embed=embed)


@bot.command(name="pingbuddy", help="Check if Bambuddy is reachable.")
async def ping_bambuddy(ctx: commands.Context):
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{BAMBUDDY_URL}/health",
                headers={"X-API-Key": BAMBUDDY_API_KEY},
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                if resp.status < 300:
                    await ctx.send(f"✅ Bambuddy is reachable at `{BAMBUDDY_URL}` (HTTP {resp.status})")
                else:
                    await ctx.send(f"⚠️ Bambuddy responded with HTTP {resp.status}")
    except Exception as e:
        await ctx.send(f"❌ Cannot reach Bambuddy at `{BAMBUDDY_URL}`:\n```{e}```")


# ─── Entry Point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    missing = [k for k, v in {
        "DISCORD_TOKEN": DISCORD_TOKEN,
        "BAMBUDDY_API_KEY": BAMBUDDY_API_KEY,
        "PRINTER_ID": PRINTER_ID,
    }.items() if not v]

    if missing:
        log.error("Missing required environment variables: %s", ", ".join(missing))
        log.error("Copy .env.example to .env and fill in the values.")
        raise SystemExit(1)

    if FORUM_CHANNEL_ID == 0:
        log.error("FORUM_CHANNEL_ID is not set. Set it in your .env file.")
        raise SystemExit(1)

    bot.run(DISCORD_TOKEN, log_handler=None)

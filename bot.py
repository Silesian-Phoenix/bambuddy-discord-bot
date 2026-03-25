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

import asyncio
import logging
import discord
from discord.ext import commands

import config
from bambuddy_client import BambuddyClient

# ─── Logging ─────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("bambuddy-bot")

# ─── Bot setup ────────────────────────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)
bot.bambuddy = BambuddyClient(config.BAMBUDDY_URL, config.BAMBUDDY_API_KEY)

EXTENSIONS = [
    "cogs.submission",  # !print command — immediate (superuser) or approval path
    "cogs.approvals",   # reaction handler — approve/deny pending requests
    "cogs.commands",    # !queue, !status, !printers, !pingbuddy
    "cogs.monitor",     # printer poll loop + notifications
]


@bot.event
async def on_ready():
    log.info("Logged in as %s (ID: %s)", bot.user, bot.user.id)
    log.info("Watching forum channel ID: %s", config.FORUM_CHANNEL_ID)
    log.info("Bambuddy: %s  |  Printer ID: %s", config.BAMBUDDY_URL, config.PRINTER_ID)
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching,
            name="for .gcode.3mf uploads",
        )
    )


# ─── Entry point ──────────────────────────────────────────────────────────────

async def main():
    async with bot:
        for ext in EXTENSIONS:
            await bot.load_extension(ext)
        await bot.start(config.DISCORD_TOKEN)


if __name__ == "__main__":
    missing = [k for k, v in {
        "DISCORD_TOKEN":    config.DISCORD_TOKEN,
        "BAMBUDDY_API_KEY": config.BAMBUDDY_API_KEY,
        "PRINTER_ID":       config.PRINTER_ID,
    }.items() if not v]

    if missing:
        log.error("Missing required environment variables: %s", ", ".join(missing))
        log.error("Copy .env.example to .env and fill in the values.")
        raise SystemExit(1)

    if config.FORUM_CHANNEL_ID == 0:
        log.error("FORUM_CHANNEL_ID is not set. Set it in your .env file.")
        raise SystemExit(1)

    asyncio.run(main())

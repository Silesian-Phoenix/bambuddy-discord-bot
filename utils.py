import re
import aiohttp
import aiofiles
import discord
from pathlib import Path


def sanitize_folder_name(name: str) -> str:
    """Strip characters invalid in folder names and truncate to 100 chars."""
    name = re.sub(r'[\\/:*?"<>|]', "", name).strip()
    return name[:100] or "Untitled"


def format_queue_position(position: int) -> str:
    suffixes = {1: "st", 2: "nd", 3: "rd"}
    return f"{position}{suffixes.get(position % 10 if position % 100 not in (11, 12, 13) else 0, 'th')}"


def printer_state_emoji(state: str) -> str:
    return {
        "idle":     "🟢",
        "printing": "🟡",
        "paused":   "🟠",
        "error":    "🔴",
        "offline":  "⚫",
        "finish":   "✅",
    }.get((state or "").lower(), "⚪")


def is_gcode_3mf(attachment: discord.Attachment) -> bool:
    return attachment.filename.lower().endswith(".gcode.3mf")


def member_is_allowed(member: discord.Member, allowed_role_ids: set[int]) -> bool:
    if not allowed_role_ids:
        return True
    return bool(allowed_role_ids.intersection({r.id for r in member.roles}))


def is_superuser(member: discord.Member, superuser_ids: set[int]) -> bool:
    return member.id in superuser_ids


async def download_url(url: str, dest: str) -> None:
    """Stream-download any URL to a local path."""
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            resp.raise_for_status()
            async with aiofiles.open(dest, "wb") as f:
                async for chunk in resp.content.iter_chunked(1024 * 64):
                    await f.write(chunk)


async def download_attachment(attachment: discord.Attachment, dest: str) -> None:
    await download_url(attachment.url, dest)

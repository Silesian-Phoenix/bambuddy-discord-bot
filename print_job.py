"""
Core print-job pipeline: upload file to Bambuddy → add to queue → post result.

Called by both the immediate (superuser) path in cogs/submission.py and the
post-approval path in cogs/approvals.py.
"""

import logging
import aiohttp
import discord

import config
import job_registry
from bambuddy_client import BambuddyClient
from utils import format_queue_position, printer_state_emoji, build_ams_mapping

log = logging.getLogger("bambuddy-bot")


async def run(
    bambuddy: BambuddyClient,
    local_path: str,
    filename: str,
    size_mb: float,
    folder_name: str,
    thread: discord.Thread,
    author: discord.Member | discord.User,
    status_msg: discord.Message,
) -> None:
    """Upload *local_path*, queue it, and edit *status_msg* with the outcome.

    All errors are caught and surfaced as embed edits — this function never raises.
    """

    async def update(desc: str, title: str = "⏳ Processing Print Job", color=discord.Color.blurple()):
        await status_msg.edit(embed=discord.Embed(title=title, description=desc, color=color))

    await update(f"Uploading `{filename}` to Bambuddy (folder: `{folder_name}`)…")

    # 1 — Resolve/create folder + upload
    try:
        folder_id = await bambuddy.get_or_create_folder(folder_name)
        log.info("Using folder '%s' (id=%s)", folder_name, folder_id)
        upload_result = await bambuddy.upload_file(local_path, filename, folder_id=folder_id)
        file_id = upload_result.get("id") or upload_result.get("file_id")
        log.info("Uploaded %s → file_id=%s", filename, file_id)
    except aiohttp.ClientResponseError as e:
        log.exception("Upload failed: %s", e)
        await update(
            f"Bambuddy rejected the upload (HTTP {e.status}).\n```{e.message}```",
            "❌ Upload Failed", discord.Color.red(),
        )
        return
    except Exception as e:
        log.exception("Upload failed: %s", e)
        await update(f"Upload error:\n```{e}```", "❌ Upload Failed", discord.Color.red())
        return

    # Register for status notifications
    job_registry.register(
        file_id=file_id,
        thread_id=thread.id,
        guild_id=thread.guild.id,
        user_id=author.id,
        filename=filename,
    )

    await update(f"Checking AMS filament compatibility…")

    # 2 — Build AMS mapping (fail only if required material type is absent)
    ams_mapping: list[int] | None = None
    ams_slot_info: list[dict] = []
    try:
        ams_slots = await bambuddy.get_ams_filaments(config.PRINTER_ID)
        file_filaments = await bambuddy.get_file_filaments(file_id)
        log.info("Fetched AMS slots: %s", ams_slots)
        log.info("Fetched file filament requirements: %s", file_filaments)
        if ams_slots and file_filaments:
            mapping, slot_info, err = build_ams_mapping(file_filaments, ams_slots)
            if err:
                log.warning("AMS mapping failed for %s: %s", filename, err)
                await update(
                    f"{err}\n\nLoad the required filament(s) and try again.",
                    "❌ AMS Mismatch", discord.Color.red(),
                )
                return
            ams_mapping = mapping or None
            ams_slot_info = slot_info
    except Exception as e:
        log.warning("Could not fetch AMS/filament info, proceeding without mapping: %s", e)

    await update(f"Adding `{filename}` to print queue…")

    # 3 — Snapshot printer state for the success embed
    try:
        printer_status = await bambuddy.get_printer_status(config.PRINTER_ID)
        state = printer_status.get("state", "unknown")
    except Exception:
        state = "unknown"

    # 4 — Add to queue
    try:
        await bambuddy.add_to_queue(config.PRINTER_ID, file_id, filename, ams_mapping=ams_mapping)
        log.info("Queued %s for printer %s", filename, config.PRINTER_ID)
    except aiohttp.ClientResponseError as e:
        log.exception("Queue failed: %s", e)
        await update(
            f"Could not add to queue (HTTP {e.status}).\n```{e.message}```",
            "❌ Queue Failed", discord.Color.red(),
        )
        return
    except Exception as e:
        log.exception("Queue failed: %s", e)
        await update(f"Queue error:\n```{e}```", "❌ Queue Failed", discord.Color.red())
        return

    # 5 — Get queue position
    try:
        queue = await bambuddy.get_queue(config.PRINTER_ID)
        position = next(
            (i + 1 for i, item in enumerate(queue) if item.get("file_id") == file_id),
            len(queue),
        )
    except Exception:
        position = None

    # 6 — Success embed
    embed = discord.Embed(title="✅ Print Job Queued!", color=discord.Color.green())
    embed.add_field(name="File",           value=f"`{filename}`",        inline=False)
    embed.add_field(name="Folder",         value=f"`{folder_name}`",     inline=False)
    embed.add_field(name="Submitted by",   value=author.mention,         inline=True)
    embed.add_field(name="Printer Status", value=f"{printer_state_emoji(state)} {state.capitalize()}", inline=True)
    if position is not None:
        embed.add_field(name="Queue Position", value=format_queue_position(position), inline=True)
    embed.add_field(name="File Size", value=f"{size_mb:.2f} MB", inline=True)
    if ams_slot_info:
        lines = []
        for s in ams_slot_info:
            raw = (s["actual_color"] or "").lstrip("#").upper()
            color = "#" + (raw[:6] if len(raw) >= 6 else raw or "?")
            lines.append(f"· {s['actual_type']} `{color}`")
        embed.add_field(name="Filaments (AMS)", value="\n".join(lines), inline=False)
    embed.set_footer(text=f"Bambuddy • {config.BAMBUDDY_URL}")

    await status_msg.edit(embed=embed)
    log.info("Successfully queued %s for %s", filename, author)

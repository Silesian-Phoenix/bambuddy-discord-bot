"""
Handles incoming .gcode.3mf file submissions from Discord forum threads:
  - on_thread_create  → picks up the starter message
  - on_message        → picks up re-uploads in existing threads
  - process_print_submission → download → upload to Bambuddy → queue → notify
"""

import asyncio
import logging
import tempfile
import aiohttp
import discord
from discord.ext import commands
from pathlib import Path

import config
import job_registry
from utils import (
    is_gcode_3mf,
    member_is_allowed,
    download_attachment,
    sanitize_folder_name,
    format_queue_position,
    printer_state_emoji,
)

log = logging.getLogger("bambuddy-bot")


class SubmissionCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def bambuddy(self):
        return self.bot.bambuddy

    # ── Events ────────────────────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread):
        """Fired when a new forum thread is created."""
        if thread.parent_id != config.FORUM_CHANNEL_ID:
            return

        await asyncio.sleep(1.5)  # wait for starter message to be available

        try:
            starter_msg = await thread.fetch_message(thread.id)
        except discord.NotFound:
            async for msg in thread.history(limit=5, oldest_first=True):
                if msg.attachments:
                    starter_msg = msg
                    break
            else:
                return

        if any(is_gcode_3mf(a) for a in starter_msg.attachments):
            await self.process_print_submission(thread, starter_msg)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Picks up re-uploads posted as follow-up messages in forum threads."""
        if message.author.bot:
            return
        if not isinstance(message.channel, discord.Thread):
            return

        thread: discord.Thread = message.channel
        if thread.parent_id != config.FORUM_CHANNEL_ID:
            return
        if message.id == thread.id:  # starter message is handled by on_thread_create
            return

        if any(is_gcode_3mf(a) for a in message.attachments):
            await self.process_print_submission(thread, message)

    # ── Core submission flow ──────────────────────────────────────────────────

    async def process_print_submission(self, thread: discord.Thread, message: discord.Message):
        """Download → upload to Bambuddy folder → add to queue → reply with status."""
        member = message.author
        if isinstance(member, discord.User):
            try:
                member = await thread.guild.fetch_member(message.author.id)
            except discord.NotFound:
                pass

        if not member_is_allowed(member, config.ALLOWED_ROLE_IDS):
            await thread.send(embed=discord.Embed(
                title="❌ Not Authorized",
                description="You don't have the required role to submit print jobs.",
                color=discord.Color.red(),
            ))
            return

        gcode_attachments = [a for a in message.attachments if is_gcode_3mf(a)]
        if not gcode_attachments:
            return

        attachment = gcode_attachments[0]
        filename = attachment.filename
        size_mb = attachment.size / (1024 * 1024)

        if size_mb > config.MAX_FILE_SIZE_MB:
            await thread.send(embed=discord.Embed(
                title="❌ File Too Large",
                description=(
                    f"`{filename}` is **{size_mb:.1f} MB** — "
                    f"the limit is **{config.MAX_FILE_SIZE_MB:.0f} MB**."
                ),
                color=discord.Color.red(),
            ))
            return

        status_msg = await thread.send(embed=discord.Embed(
            title="⏳ Processing Print Job",
            description=f"Downloading `{filename}`…",
            color=discord.Color.blurple(),
        ))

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

            # 2 — Resolve/create folder then upload
            try:
                folder_id = await self.bambuddy.get_or_create_folder(folder_name)
                log.info("Using folder '%s' (id=%s)", folder_name, folder_id)
                upload_result = await self.bambuddy.upload_file(local_path, filename, folder_id=folder_id)
                file_id = upload_result.get("id") or upload_result.get("file_id")
                log.info("Uploaded %s → file_id=%s", filename, file_id)
            except aiohttp.ClientResponseError as e:
                log.exception("Upload failed: %s", e)
                await update_status(
                    f"Bambuddy rejected the upload (HTTP {e.status}).\n```{e.message}```",
                    "❌ Upload Failed", discord.Color.red(),
                )
                return
            except Exception as e:
                log.exception("Upload failed: %s", e)
                await update_status(f"Upload error:\n```{e}```", "❌ Upload Failed", discord.Color.red())
                return

        # Register for status notifications (outside the tempdir block)
        job_registry.register(
            file_id=file_id,
            thread_id=thread.id,
            guild_id=thread.guild.id,
            user_id=message.author.id,
            filename=filename,
        )

        await update_status(f"Adding `{filename}` to print queue…")

        # 3 — Get current printer state for the success embed
        try:
            printer_status = await self.bambuddy.get_printer_status(config.PRINTER_ID)
            state = printer_status.get("state", "unknown")
        except Exception:
            state = "unknown"

        # 4 — Add to queue
        try:
            await self.bambuddy.add_to_queue(config.PRINTER_ID, file_id, filename)
            log.info("Queued %s for printer %s", filename, config.PRINTER_ID)
        except aiohttp.ClientResponseError as e:
            log.exception("Queue failed: %s", e)
            await update_status(
                f"Could not add to queue (HTTP {e.status}).\n```{e.message}```",
                "❌ Queue Failed", discord.Color.red(),
            )
            return
        except Exception as e:
            log.exception("Queue failed: %s", e)
            await update_status(f"Queue error:\n```{e}```", "❌ Queue Failed", discord.Color.red())
            return

        # 5 — Get queue position
        try:
            queue = await self.bambuddy.get_queue(config.PRINTER_ID)
            position = next(
                (i + 1 for i, item in enumerate(queue) if item.get("file_id") == file_id),
                len(queue),
            )
        except Exception:
            position = None

        # 6 — Success embed
        embed = discord.Embed(title="✅ Print Job Queued!", color=discord.Color.green())
        embed.add_field(name="File",         value=f"`{filename}`",         inline=False)
        embed.add_field(name="Folder",       value=f"`{folder_name}`",      inline=False)
        embed.add_field(name="Submitted by", value=message.author.mention,  inline=True)
        embed.add_field(name="Printer Status", value=f"{printer_state_emoji(state)} {state.capitalize()}", inline=True)
        if position is not None:
            embed.add_field(name="Queue Position", value=format_queue_position(position), inline=True)
        embed.add_field(name="File Size", value=f"{size_mb:.2f} MB", inline=True)
        embed.set_footer(text=f"Bambuddy • {config.BAMBUDDY_URL}")

        await status_msg.edit(embed=embed)
        log.info("Successfully queued %s for %s", filename, message.author)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SubmissionCog(bot))

"""
Handles the !print command.

Superusers (SUPERUSER_IDS) → immediate download → upload → queue.
Everyone else              → approval request posted; approver reacts to proceed.
"""

import logging
import tempfile
import discord
from discord.ext import commands
from pathlib import Path

import config
import approval_registry
import print_job
from utils import (
    is_gcode_3mf,
    member_is_allowed,
    is_superuser,
    download_attachment,
    sanitize_folder_name,
)

log = logging.getLogger("bambuddy-bot")

_APPROVE_EMOJI = "✅"
_DENY_EMOJI    = "❌"


class SubmissionCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        approval_registry.load()

    @property
    def bambuddy(self):
        return self.bot.bambuddy

    # ── Command ───────────────────────────────────────────────────────────────

    @commands.command(name="print", help="Submit a .gcode.3mf file for printing.")
    async def print_cmd(self, ctx: commands.Context):
        """Usage: attach a .gcode.3mf file to your !print message."""

        # Must be inside a forum thread we're watching
        if not isinstance(ctx.channel, discord.Thread):
            await ctx.send(embed=discord.Embed(
                title="❌ Wrong Channel",
                description="Use `!print` inside a forum thread in the print-request channel.",
                color=discord.Color.red(),
            ))
            return

        thread: discord.Thread = ctx.channel
        if thread.parent_id != config.FORUM_CHANNEL_ID:
            await ctx.send(embed=discord.Embed(
                title="❌ Wrong Channel",
                description="Use `!print` inside a forum thread in the print-request channel.",
                color=discord.Color.red(),
            ))
            return

        # Role gate
        member = ctx.author
        if not member_is_allowed(member, config.ALLOWED_ROLE_IDS):
            await ctx.send(embed=discord.Embed(
                title="❌ Not Authorized",
                description="You don't have the required role to submit print jobs.",
                color=discord.Color.red(),
            ))
            return

        # File attachment check
        gcode_files = [a for a in ctx.message.attachments if is_gcode_3mf(a)]
        if not gcode_files:
            await ctx.send(embed=discord.Embed(
                title="❌ No File Attached",
                description="Attach a `.gcode.3mf` file to your `!print` message.",
                color=discord.Color.red(),
            ))
            return

        attachment = gcode_files[0]
        filename   = attachment.filename
        size_mb    = attachment.size / (1024 * 1024)
        folder_name = sanitize_folder_name(thread.name)

        # Size guard
        if size_mb > config.MAX_FILE_SIZE_MB:
            await ctx.send(embed=discord.Embed(
                title="❌ File Too Large",
                description=(
                    f"`{filename}` is **{size_mb:.1f} MB** — "
                    f"the limit is **{config.MAX_FILE_SIZE_MB:.0f} MB**."
                ),
                color=discord.Color.red(),
            ))
            return

        if is_superuser(member, config.SUPERUSER_IDS):
            await self._process_immediately(ctx, thread, attachment, filename, size_mb, folder_name)
        else:
            await self._request_approval(ctx, thread, attachment, filename, size_mb, folder_name)

    # ── Immediate path (superusers) ───────────────────────────────────────────

    async def _process_immediately(
        self,
        ctx: commands.Context,
        thread: discord.Thread,
        attachment: discord.Attachment,
        filename: str,
        size_mb: float,
        folder_name: str,
    ) -> None:
        status_msg = await ctx.send(embed=discord.Embed(
            title="⏳ Processing Print Job",
            description=f"Downloading `{filename}`…",
            color=discord.Color.blurple(),
        ))

        with tempfile.TemporaryDirectory() as tmpdir:
            local_path = str(Path(tmpdir) / filename)
            try:
                await download_attachment(attachment, local_path)
                log.info("Downloaded %s (%.1f MB)", filename, size_mb)
            except Exception as e:
                log.exception("Download failed: %s", e)
                await status_msg.edit(embed=discord.Embed(
                    title="❌ Download Failed",
                    description=f"Failed to download `{filename}`:\n```{e}```",
                    color=discord.Color.red(),
                ))
                return

            await print_job.run(
                self.bambuddy, local_path, filename, size_mb,
                folder_name, thread, ctx.author, status_msg,
            )

    # ── Approval path (regular users) ─────────────────────────────────────────

    async def _request_approval(
        self,
        ctx: commands.Context,
        thread: discord.Thread,
        attachment: discord.Attachment,
        filename: str,
        size_mb: float,
        folder_name: str,
    ) -> None:
        if not config.APPROVER_ROLE_IDS:
            await ctx.send(embed=discord.Embed(
                title="❌ Approval Not Configured",
                description=(
                    "Print approval is required but `APPROVER_ROLE_IDS` is not set. "
                    "Ask an admin to configure it."
                ),
                color=discord.Color.red(),
            ))
            return

        approver_mention = " ".join(
            f"<@&{role_id}>"
            for role_id in config.APPROVER_ROLE_IDS
        )
        embed = discord.Embed(
            title="🔐 Print Approval Required",
            color=discord.Color.orange(),
        )
        embed.add_field(name="File",         value=f"`{filename}`",      inline=False)
        embed.add_field(name="Size",         value=f"{size_mb:.2f} MB", inline=True)
        embed.add_field(name="Requested by", value=ctx.author.mention,  inline=True)
        embed.set_footer(text=f"React {_APPROVE_EMOJI} to approve or {_DENY_EMOJI} to deny.")

        request_msg = await ctx.send(content=approver_mention, embed=embed, allowed_mentions=discord.AllowedMentions(roles=True),)
        await request_msg.add_reaction(_APPROVE_EMOJI)
        await request_msg.add_reaction(_DENY_EMOJI)

        approval_registry.add(
            message_id=request_msg.id,
            thread_id=thread.id,
            guild_id=thread.guild.id,
            user_id=ctx.author.id,
            filename=filename,
            attachment_url=attachment.url,
            size_bytes=attachment.size,
            folder_name=folder_name,
        )
        log.info(
            "Approval request posted for %s (message_id=%s user=%s)",
            filename, request_msg.id, ctx.author,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SubmissionCog(bot))

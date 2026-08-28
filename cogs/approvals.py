"""
Handles approval/denial reactions on pending print-request messages.

When the configured APPROVER_ID reacts ✅ or ❌ to an approval-request message:
  ✅ → download the stored attachment URL, upload to Bambuddy, queue, notify submitter
  ❌ → notify submitter that their request was denied
"""

import logging
import tempfile
import discord
from discord.ext import commands
from pathlib import Path

import config
import approval_registry
import print_job
from utils import download_url

log = logging.getLogger("bambuddy-bot")

_APPROVE_EMOJI = "✅"
_DENY_EMOJI    = "❌"


class ApprovalsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def bambuddy(self):
        return self.bot.bambuddy

    # ── Reaction listener ─────────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        # Ignore the bot's own reactions
        if payload.user_id == self.bot.user.id:
            return

        request = approval_registry.get(payload.message_id)
        if request is None:
            return  # not an approval-request message

        # Only members with one of the configured approver roles may act
        if not await self._user_has_approver_role(payload):
            return

        emoji = str(payload.emoji)
        if emoji == _APPROVE_EMOJI:
            await self._approve(payload, request)
        elif emoji == _DENY_EMOJI:
            await self._deny(payload, request)

    # ── Approve ───────────────────────────────────────────────────────────────

    async def _approve(self, payload: discord.RawReactionActionEvent, request: dict) -> None:
        approval_registry.remove(payload.message_id)

        # Update the approval-request message so it shows as resolved
        await self._edit_request_message(
            payload,
            title="✅ Print Approved",
            description=(
                f"`{request['filename']}` was approved by <@{payload.user_id}>. "
                "Processing…"
            ),
            color=discord.Color.green(),
        )

        thread = await self._get_thread(request["thread_id"])
        if thread is None:
            log.warning("Could not find thread %s for approved job", request["thread_id"])
            return

        user_mention = f"<@{request['user_id']}>"
        status_msg = await thread.send(
            content=user_mention,
            embed=discord.Embed(
                title="⏳ Processing Print Job",
                description=f"Your print was approved! Downloading `{request['filename']}`…",
                color=discord.Color.blurple(),
            ),
        )

        size_mb = request["size_bytes"] / (1024 * 1024)

        with tempfile.TemporaryDirectory() as tmpdir:
            local_path = str(Path(tmpdir) / request["filename"])
            try:
                await download_url(request["attachment_url"], local_path)
                log.info("Downloaded approved file %s (%.1f MB)", request["filename"], size_mb)
            except Exception as e:
                log.exception("Download failed for approved job: %s", e)
                await status_msg.edit(embed=discord.Embed(
                    title="❌ Download Failed",
                    description=f"Could not download `{request['filename']}`:\n```{e}```",
                    color=discord.Color.red(),
                ))
                return

            author = await self._get_user(request["user_id"])
            await print_job.run(
                self.bambuddy,
                local_path,
                request["filename"],
                size_mb,
                request["folder_name"],
                thread,
                author,
                status_msg,
            )

    # ── Deny ─────────────────────────────────────────────────────────────────

    async def _deny(self, payload: discord.RawReactionActionEvent, request: dict) -> None:
        approval_registry.remove(payload.message_id)

        await self._edit_request_message(
            payload,
            title="❌ Print Denied",
            description=f"`{request['filename']}` was denied by <@{payload.user_id}>.",
            color=discord.Color.red(),
        )

        thread = await self._get_thread(request["thread_id"])
        if thread is None:
            return

        user_mention = f"<@{request['user_id']}>"
        await thread.send(
            content=user_mention,
            embed=discord.Embed(
                title="❌ Print Request Denied",
                description=f"`{request['filename']}` was not approved for printing.",
                color=discord.Color.red(),
            ),
        )
        log.info("Denied print request for %s (message_id=%s)", request["filename"], payload.message_id)

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _edit_request_message(
        self,
        payload: discord.RawReactionActionEvent,
        title: str,
        description: str,
        color: discord.Color,
    ) -> None:
        try:
            ch = self.bot.get_channel(payload.channel_id)
            if ch is None:
                ch = await self.bot.fetch_channel(payload.channel_id)
            msg = await ch.fetch_message(payload.message_id)
            await msg.edit(
                content=None,
                embed=discord.Embed(title=title, description=description, color=color),
            )
        except Exception as e:
            log.warning("Could not edit approval request message: %s", e)

    async def _get_thread(self, thread_id: int) -> discord.Thread | None:
        ch = self.bot.get_channel(thread_id)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(thread_id)
            except Exception:
                return None
        return ch if isinstance(ch, discord.Thread) else None

    async def _get_user(self, user_id: int) -> discord.User | None:
        user = self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except Exception:
                pass
        return user


    async def _user_has_approver_role(self, payload: discord.RawReactionActionEvent) -> bool:
        if not config.APPROVER_ROLE_IDS:
            log.warning("No APPROVER_ROLE_IDS configured; approval reactions are ignored")
            return False

        if payload.guild_id is None:
            return False

        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            try:
                guild = await self.bot.fetch_guild(payload.guild_id)
            except Exception as e:
                log.warning("Could not fetch guild %s: %s", payload.guild_id, e)
                return False

        member = payload.member

        if member is None:
            try:
                member = await guild.fetch_member(payload.user_id)
            except Exception as e:
                log.warning("Could not fetch member %s from guild %s: %s", payload.user_id, payload.guild_id, e)
                return False

        member_role_ids = {role.id for role in member.roles}
        approver_role_ids = set(config.APPROVER_ROLE_IDS)

        return bool(member_role_ids & approver_role_ids)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ApprovalsCog(bot))

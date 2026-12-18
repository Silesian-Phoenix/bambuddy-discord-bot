"""Persistent buttons and legacy reactions, sharing a single locked decision path."""
import asyncio
import logging
import discord
from discord.ext import commands

import approval_registry
import job_registry
import print_job
import maintenance
from cards import job_card, quote
from permissions import can_approve

log = logging.getLogger("bambuddy-bot")


class RejectModal(discord.ui.Modal, title="Powód odrzucenia"):
    reason = discord.ui.TextInput(label="Co należy poprawić?", style=discord.TextStyle.paragraph,
        max_length=600, required=True)

    def __init__(self, cog, message_id, channel_id):
        super().__init__(timeout=300)
        self.cog, self.message_id, self.channel_id = cog, message_id, channel_id

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.cog.decide(self.message_id, self.channel_id,
            interaction.guild, interaction.user.id, False, str(self.reason))
        await interaction.followup.send(result, ephemeral=True)


class ApprovalView(discord.ui.View):
    def __init__(self, cog, state="pending"):
        super().__init__(timeout=None)
        self.cog = cog
        self.approve.label = {"retry": "Ponów", "needs_filament_confirmation": "Potwierdź zamianę AMS",
            "uncertain": "Sprawdź wynik", "queue_submitting": "Sprawdź wynik"}.get(state, "Zatwierdź")
        self.reject.disabled = state in ("uncertain", "queue_submitting")

    @discord.ui.button(label="Zatwierdź", style=discord.ButtonStyle.success, custom_id="bb:approve:v1")
    async def approve(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.cog.decide(interaction.message.id, interaction.channel_id,
            interaction.guild, interaction.user.id, True)
        await interaction.followup.send(result, ephemeral=True)

    @discord.ui.button(label="Odrzuć", style=discord.ButtonStyle.danger, custom_id="bb:reject:v1")
    async def reject(self, interaction, button):
        if not can_approve(interaction.user):
            await interaction.response.send_message("Nie masz uprawnień opiekuna.", ephemeral=True)
            return
        await interaction.response.send_modal(RejectModal(self.cog, interaction.message.id, interaction.channel_id))

    async def on_error(self, interaction, error, item):
        log.error("Approval interaction failed: %s", type(error).__name__)
        text = "Nie udało się dokończyć operacji. Nie wysyłaj pliku ponownie; sprawdź kartę zgłoszenia."
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)


class ApprovalsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._lock = asyncio.Lock()
        self._restored = False

    async def cog_load(self):
        self.bot.add_view(ApprovalView(self))

    @commands.Cog.listener()
    async def on_ready(self):
        if self._restored:
            return
        self._restored = True
        # Restore controls on old pending cards without pinging users.
        for mid, request in approval_registry.all_requests().items():
            async with self._lock:
                request = approval_registry.get(mid)
                if request is None:
                    continue
                try:
                    request["message_id"] = int(mid)
                    if request.get("state") == "processing":
                        request["state"] = "retry"
                        request["detail"] = "Przygotowanie przerwano restartem. Możesz ponowić."
                    if request.get("state") == "queue_submitting":
                        request["state"] = "uncertain"
                    approval_registry.put(mid, request)
                    thread = self.bot.get_channel(request["thread_id"]) or await self.bot.fetch_channel(request["thread_id"])
                    message = await thread.fetch_message(int(mid))
                    job = job_registry.get(mid)
                    if job and job.get("queue_id"):
                        approval_registry.remove(mid)
                        await message.edit(content=None, embed=job_card(job), view=None)
                    elif request.get("state") == "rejected":
                        await message.edit(content=None, embed=job_card(request, detail=request.get("detail")), view=None)
                        approval_registry.remove(mid)
                    else:
                        await self.refresh(message, request)
                except Exception as exc:
                    log.warning("Could not restore approval card %s: %s", mid, type(exc).__name__)

    async def refresh(self, message, request):
        await message.edit(content=None, embed=job_card(request, detail=request.get("detail")),
            view=ApprovalView(self, request.get("state", "pending")))

    async def decide(self, mid, channel_id, guild, user_id, approve, reason=None):
        if maintenance.active():
            return "Trwa aktualizacja bota. Zgłoszenie zostało zachowane; spróbuj za chwilę."
        if guild is None:
            return "Ta operacja jest dostępna wyłącznie na serwerze Discord."
        # Resolve roles freshly for every operation, including modal submissions.
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return "Nie udało się sprawdzić uprawnień. Spróbuj ponownie."
        if not can_approve(member):
            return "Nie masz uprawnień opiekuna."
        async with self._lock:
            if maintenance.active():
                return "Trwa aktualizacja bota. Spróbuj za chwilę."
            request = approval_registry.get(mid)
            if request is None:
                return "To zgłoszenie zostało już obsłużone."
            if request["guild_id"] != guild.id or request["thread_id"] != channel_id:
                return "Zgłoszenie nie pasuje do tego kanału."
            request["message_id"] = int(mid)
            thread = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            message = await thread.fetch_message(mid)
            if not approve:
                if request.get("state") in ("queue_submitting", "uncertain"):
                    return "Najpierw sprawdź wynik wysłania w Bambuddy. Odrzucenie nie anuluje zadania kolejki."
                request.update(state="rejected", approved_by=user_id, detail=reason or "Odrzucone przez opiekuna.")
                # Persist terminal decision before editing UI, retain on Discord failure.
                approval_registry.put(mid, request)
                await message.edit(content=None, embed=job_card(request, detail=reason or "Odrzucone przez opiekuna."), view=None)
                approval_registry.remove(mid)
                await thread.send(f"<@{request['user_id']}> — zgłoszenie odrzucone.\n"
                    f"{quote(request['detail'], 600)}\nKarta: {message.jump_url}",
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=request["user_id"])]))
                return "Zgłoszenie odrzucone."
            if request.get("state") == "rejected":
                return "Zgłoszenie zostało odrzucone."
            confirm = request.get("state") == "needs_filament_confirmation"
            request["approved_by"] = user_id
            try:
                result = await print_job.run(self.bot.bambuddy, request, thread, message, confirm)
            finally:
                remaining = approval_registry.get(mid)
                if remaining and remaining.get("state") != "rejected":
                    await self.refresh(message, remaining)
            return {"queued": "Zadanie znajduje się w kolejce.", "retry": "Wystąpił problem — szczegóły na karcie; możesz ponowić.",
                "needs_filament_confirmation": "Sprawdź przypisanie AMS na karcie i potwierdź zamianę.",
                "uncertain": "Ponowne wysyłanie zablokowane. Sprawdź wynik w Bambuddy."}[result]

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        if payload.user_id == self.bot.user.id or str(payload.emoji) not in ("✅", "❌"):
            return
        if approval_registry.get(payload.message_id) is None:
            return
        guild = self.bot.get_guild(payload.guild_id) if payload.guild_id else None
        if guild is None:
            return
        try:
            await self.decide(payload.message_id, payload.channel_id, guild, payload.user_id,
                str(payload.emoji) == "✅")
        except Exception as exc:
            log.warning("Legacy reaction failed: %s", type(exc).__name__)


async def setup(bot):
    await bot.add_cog(ApprovalsCog(bot))

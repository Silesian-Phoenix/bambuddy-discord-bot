"""Polish commands; confirmation UI for physical plate actions and cancellation."""
import asyncio
import logging
import aiohttp
import discord
from discord.ext import commands
import config
import job_registry
import maintenance
import user_mapping
from cards import safe, duration
from permissions import can_approve, can_clear_plate
from printers import printer_autocomplete, label
from queue_card import current_activity, queue_estimate

log = logging.getLogger("bambuddy-bot")


class ConfirmAction(discord.ui.View):
    def __init__(self, cog, user_id, guild_id, action, item_id=None, *, printer_id):
        super().__init__(timeout=60)
        self.cog, self.user_id, self.guild_id = cog, user_id, guild_id
        self.action, self.item_id = action, item_id
        self.printer_id = str(printer_id)
        self._lock = asyncio.Lock()
        self.used = False
        self.message = None
        self.confirm.label = "Płyta jest pusta — potwierdzam" if action == "plate" else "Anuluj to zadanie"

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Potwierdź", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        if maintenance.active():
            await interaction.response.send_message("Trwa aktualizacja bota. Spróbuj za chwilę.", ephemeral=True)
            return
        if interaction.user.id != self.user_id or interaction.guild_id != self.guild_id:
            await interaction.response.send_message("To potwierdzenie należy do innej osoby.", ephemeral=True)
            return
        # A component update keeps the original confirmation as the edit target.
        # Its ephemeral message cannot be edited through the channel Message API.
        await interaction.response.defer(thinking=False)
        async with self._lock:
            if maintenance.active():
                await interaction.followup.send("Trwa aktualizacja bota. Spróbuj za chwilę.", ephemeral=True)
                return
            if self.used:
                await interaction.followup.send("Ta operacja została już obsłużona.", ephemeral=True)
                return
            try:
                member = await interaction.guild.fetch_member(interaction.user.id)
                if self.action == "plate":
                    if not can_clear_plate(member):
                        await interaction.followup.send("Nie masz uprawnień operatora.", ephemeral=True)
                        return
                    # FAILED = nieudany lub anulowany wydruk: na płycie też zostaje plastik do usunięcia.
                    status = await self.cog.bambuddy.get_printer_status(self.printer_id)
                    if status.get("connected") is False or str(status.get("state", "")).lower() not in ("idle", "finish", "finished", "completed", "failed"):
                        await interaction.followup.send("Stan drukarki nie pozwala bezpiecznie potwierdzić pustej płyty.", ephemeral=True)
                        return
                    self.used = True  # No automatic repeat after an ambiguous response.
                    await self.cog.bambuddy.clear_plate(self.printer_id)
                    text = "Potwierdzono opróżnienie płyty. Bambuddy może uruchomić kolejne zadanie."
                else:
                    item = await self.cog.bambuddy.get_queue_item(self.item_id)
                    job = job_registry.get_for_queue_item(item)
                    if not (can_approve(member) or (job and job["user_id"] == member.id)):
                        await interaction.followup.send("Możesz anulować tylko własne zadanie.", ephemeral=True)
                        return
                    if (str(item.get("id")) != str(self.item_id) or
                            item.get("status") != "pending" or str(item.get("printer_id")) != self.printer_id):
                        await interaction.followup.send("Zadanie nie oczekuje już w tej kolejce. Nie przerwano druku.", ephemeral=True)
                        return
                    self.used = True
                    await self.cog.bambuddy.cancel_queue_item(self.item_id)
                    text = "Wysłano anulowanie zadania kolejki. Karta zaktualizuje się po potwierdzeniu przez Bambuddy."
            except Exception as exc:
                http_status = exc.status if isinstance(exc, aiohttp.ClientResponseError) else None
                log.warning("Confirmed action failed: action=%s printer=%s error=%s http=%s",
                            self.action, self.printer_id, type(exc).__name__, http_status)
                text = "Nie potwierdzono wyniku. Sprawdź stan w Bambuddy przed kolejną próbą."
                if http_status == 403:
                    scope = "can_control_printer (sterowanie drukarką)" if self.action == "plate" else "can_queue (zarządzanie kolejką)"
                    text = (f"Bambuddy odmówiło dostępu (HTTP 403). Sprawdź uprawnienie klucza API: {scope}, "
                            "uprawnienia jego właściciela i dostęp do wybranej drukarki. Bot nie ponawia operacji. "
                            "Jeśli odmowa dotyczy odczytu stanu, sprawdź również can_read_status.")
                elif http_status == 401:
                    text = "Bambuddy odrzuciło uwierzytelnienie (HTTP 401). Sprawdź ważność klucza API bota. Bot nie ponawia operacji."
                elif http_status is not None:
                    text = f"API Bambuddy zwróciło HTTP {http_status}. " + text
                await interaction.followup.send(text, ephemeral=True)
                return
            # The API action succeeded. A Discord edit failure must never change
            # that result or invite another cancellation/physical plate command.
            for child in self.children:
                child.disabled = True
            self.stop()
            try:
                await interaction.edit_original_response(content=text, embed=None, view=self)
            except discord.HTTPException as exc:
                log.warning("Action succeeded; confirmation edit failed: %s", type(exc).__name__)
            try:
                await interaction.followup.send(text, ephemeral=True)
            except discord.HTTPException as exc:
                log.warning("Action succeeded; confirmation followup failed: %s", type(exc).__name__)


class CommandsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @property
    def bambuddy(self):
        return self.bot.bambuddy

    @commands.hybrid_command(name="kolejka", aliases=["queue"], description="Pokaż bieżący wydruk i kolejkę wybranej drukarki.")
    @discord.app_commands.autocomplete(drukarka=printer_autocomplete)
    @commands.guild_only()
    async def show_queue(self, ctx, drukarka: str):
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        printer = await self.bot.printers.resolve(drukarka)
        printer_id = str(printer["id"])
        status, queue = await asyncio.gather(
            self.bambuddy.get_printer_status(printer_id),
            self.bambuddy.get_queue(printer_id), return_exceptions=True)
        # Each read can fail independently. Unknown is not the same as idle/empty.
        if isinstance(status, Exception):
            log.warning("Queue telemetry unavailable: %s", type(status).__name__)
            status = None
        if isinstance(status, dict) and str(status.get("state", "")).lower() in ("running", "printing", "pause", "paused"):
            status = dict(status)
            try:
                user = await self.bambuddy.get_current_print_user(printer_id)
                status["system_username"] = user.get("username")
            except Exception:
                status["system_username"] = None  # Do not lose the queue if user lookup fails.
        if isinstance(queue, Exception) or not isinstance(queue, list):
            log.warning("Queue list unavailable: %s", type(queue).__name__)
            queue = None
        count = len(queue) if queue is not None else 0
        pages = max(1, (count + 9) // 10)
        for offset in range(0, max(1, count), 10):
            lines = []
            for index, item in enumerate((queue or [])[offset:offset+10], offset+1):
                job = job_registry.get_for_queue_item(item)
                username = item.get('created_by_username') or 'autor nieznany'
                mapped = user_mapping.discord_id(username)
                who = (f"bot Discord · <@{job['user_id']}>" if job else
                       (f"spoza bota · <@{mapped}> · Bambuddy: {safe(username,60)}" if mapped else
                        f"spoza bota · Bambuddy: {safe(username,60)}"))
                name = safe(item.get("library_file_name") or item.get("archive_name") or "Wydruk", 130)
                lines.append(f"**{index}.** {name} — {who} · ID {item['id']}")
            if queue is None:
                pending = "**Oczekujące**\n⚠️ Nie udało się odczytać kolejki. Spróbuj ponownie."
            else:
                pending = f"**Oczekujące ({count})**\n" + ("\n".join(lines) or "Brak oczekujących zadań.")
            description = (current_activity(status) + "\n\n" + queue_estimate(status, queue) + "\n\n" if offset == 0 else "") + pending
            embed = discord.Embed(title=f"🖨️ {safe(label(printer),150)} · Kolejka",
                description=description, color=0x5865F2)
            embed.set_footer(text=f"Stan z chwili wywołania • strona {offset // 10 + 1}/{pages} • /anuluj dotyczy tylko oczekujących")
            await ctx.send(embed=embed)

    @commands.hybrid_command(name="anuluj", aliases=["cancel"], description="Anuluj oczekującą pozycję w kolejce wybranej drukarki.")
    @discord.app_commands.autocomplete(drukarka=printer_autocomplete)
    @commands.guild_only()
    async def cancel_print(self, ctx, drukarka: str, pozycja: int):
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        printer = await self.bot.printers.resolve(drukarka)
        queue = await self.bambuddy.get_queue(str(printer["id"]))
        position = pozycja
        if not 1 <= position <= len(queue):
            await ctx.send("Podaj aktualną pozycję zadania. Listę pokaże /kolejka z wyborem drukarki.")
            return
        item = queue[position-1]
        job = job_registry.get_for_queue_item(item)
        if not (can_approve(ctx.author) or (job and job["user_id"] == ctx.author.id)):
            await ctx.send("Możesz anulować tylko własne zadanie, chyba że jesteś opiekunem.")
            return
        view = ConfirmAction(self, ctx.author.id, ctx.guild.id, "cancel", str(item["id"]), printer_id=printer["id"])
        view.message = await ctx.send(f"Drukarka: **{safe(label(printer))}**. Anulować **{safe(item.get('library_file_name') or 'wydruk')}** (ID {item['id']})? Potwierdzenie ważne 60 sekund.", view=view)

    @commands.hybrid_command(name="status", description="Pokaż stan wybranej drukarki.")
    @discord.app_commands.autocomplete(drukarka=printer_autocomplete)
    @commands.guild_only()
    async def printer_status(self, ctx, drukarka: str):
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        printer = await self.bot.printers.resolve(drukarka)
        status = await self.bambuddy.get_printer_status(str(printer["id"]))
        state = str(status.get("state", "unknown")).lower()
        labels = {"running":"Drukowanie", "printing":"Drukowanie", "pause":"Pauza", "paused":"Pauza",
            "finish":"Zakończony", "idle":"Bezczynna", "failed":"Błąd", "offline":"Offline"}
        embed = discord.Embed(title=f"🖨️ {safe(label(printer),200)}", color=0x5865F2)
        embed.add_field(name="Stan", value=labels.get(state, safe(state)))
        if status.get("current_print"):
            embed.add_field(name="Plik", value=safe(status["current_print"], 250), inline=False)
        for field, field_label in (("progress", "Postęp"), ("layer_num", "Warstwa")):
            if status.get(field) is not None:
                value = f"{status[field]}%" if field == "progress" else f"{status[field]} / {status.get('total_layers', '?')}"
                embed.add_field(name=field_label, value=value)
        if status.get("remaining_time") is not None:
            embed.add_field(name="Pozostało około", value=duration(status["remaining_time"]))
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="drukarki", aliases=["printers"], description="Lista nazw i modeli drukarek w Bambuddy.")
    @commands.guild_only()
    async def list_printers(self, ctx):
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        printers = await self.bambuddy.get_printers()
        lines = [f"{safe(p.get('name', 'Drukarka'))} · {safe(p.get('model', ''))} · ID {p['id']}" for p in printers]
        await ctx.send(embed=discord.Embed(title="Drukarki", description=("\n".join(lines) or "Brak drukarek")[:4000], color=0x5865F2))

    @commands.hybrid_command(name="plyta", aliases=["clearplate"], description="Operator: potwierdź opróżnienie płyty wybranej drukarki.")
    @discord.app_commands.autocomplete(drukarka=printer_autocomplete)
    @commands.guild_only()
    async def clear_plate(self, ctx, drukarka: str):
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        if not can_clear_plate(ctx.author):
            await ctx.send("Potwierdzenie pustej płyty jest dostępne wyłącznie operatorom.")
            return
        printer = await self.bot.printers.resolve(drukarka)
        view = ConfirmAction(self, ctx.author.id, ctx.guild.id, "plate", printer_id=printer["id"])
        view.message = await ctx.send(f"Drukarka: **{safe(label(printer))}**. **Najpierw fizycznie usuń wydruk i sprawdź płytę.** Potwierdzenie może uruchomić kolejne zadanie. Ważne 60 sekund.", view=view)

    @commands.hybrid_command(name="pingbuddy", description="Sprawdź połączenie z Bambuddy.")
    @commands.guild_only()
    async def ping_bambuddy(self, ctx):
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
            async with session.get(f"{config.BAMBUDDY_URL}/health", headers={"X-API-Key": config.BAMBUDDY_API_KEY}) as response:
                await ctx.send("✅ Bambuddy odpowiada." if response.status < 300 else f"⚠️ Bambuddy zwróciło HTTP {response.status}.")


async def setup(bot):
    await bot.add_cog(CommandsCog(bot))

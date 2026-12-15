"""One durable card per submission, with legacy !print preserved."""
import discord
import tempfile
from pathlib import Path
from discord.ext import commands
import config
import approval_registry
import maintenance
from cards import job_card
from utils import is_gcode_3mf, member_is_allowed, download_url
from printers import printer_autocomplete
from filename_policy import FilenameError, validate as validate_filename


class SubmissionCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_command(name="drukuj", aliases=["print"], description="Zgłoś plik .gcode.3mf na wybraną drukarkę.")
    @discord.app_commands.describe(drukarka="Nazwa lub jednoznaczny model drukarki z Bambuddy", plik="Plik .gcode.3mf przygotowany dla wybranej drukarki")
    @discord.app_commands.autocomplete(drukarka=printer_autocomplete)
    @commands.guild_only()
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def print_cmd(self, ctx, drukarka: str, plik: discord.Attachment):
        if ctx.interaction:
            await ctx.defer(ephemeral=True)
        if maintenance.active():
            await ctx.send("Trwa aktualizacja bota. Spróbuj za chwilę.")
            return
        thread = ctx.channel
        if not isinstance(thread, discord.Thread) or thread.parent_id != config.FORUM_CHANNEL_ID:
            await ctx.send("Użyj /drukuj w wątku kanału przeznaczonego na wydruki. Tekstowo: `!print NazwaDrukarki` + załącznik.")
            return
        if not member_is_allowed(ctx.author, config.ALLOWED_ROLE_IDS):
            await ctx.send("Nie masz roli uprawniającej do zgłaszania wydruków.")
            return
        if not is_gcode_3mf(plik):
            await ctx.send("Wybierz plik `.gcode.3mf`.")
            return
        if not ctx.interaction and len(ctx.message.attachments) != 1:
            await ctx.send("Dołącz dokładnie jeden plik `.gcode.3mf`.")
            return
        a = plik
        if a.size > config.MAX_FILE_SIZE_MB * 1048576:
            await ctx.send(f"Plik przekracza limit {config.MAX_FILE_SIZE_MB:.0f} MB.")
            return
        if not (config.APPROVER_ROLE_IDS or config.APPROVER_ID or ctx.author.id in config.SUPERUSER_IDS):
            await ctx.send("Nie skonfigurowano opiekuna wydruków. Skontaktuj się z administratorem.")
            return
        submission_id = ctx.interaction.id if ctx.interaction else ctx.message.id
        if any(r.get("submission_id", r.get("source_message_id")) == submission_id for r in approval_registry.all_requests().values()):
            await ctx.send("Ta wiadomość ma już oczekujące zgłoszenie.")
            return
        printer = await self.bot.printers.resolve(drukarka)
        if ctx.interaction and a.size > thread.guild.filesize_limit:
            await ctx.send("Plik przekracza limit załącznika bota na tym serwerze. Użyj `!print NazwaDrukarki` z załącznikiem.")
            return
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "upload.gcode.3mf")
            try:
                await download_url(a.url, path)
            except Exception:
                await ctx.send("Nie udało się pobrać załącznika do sprawdzenia. Spróbuj ponownie.")
                return
            try:
                library_filename = validate_filename(a.filename, printer, path,
                    getattr(ctx.author, "display_name", ""), getattr(ctx.author, "name", ""))
            except FilenameError as exc:
                await ctx.send(f"❌ Zgłoszenie odrzucone: {exc}")
                return
            await self._submit(ctx, thread, a, path, printer, submission_id, library_filename)

    async def _submit(self, ctx, thread, a, path, printer, submission_id, library_filename):
        request = dict(thread_id=thread.id, guild_id=thread.guild.id, user_id=ctx.author.id,
            filename=library_filename, original_filename=a.filename, size_bytes=a.size,
            state="pending", printer_id=str(printer["id"]),
            printer_name=printer.get("name"), printer_model=printer.get("model"))
        # Send without controls; persist before allowing any decision.
        mentions = " ".join(f"<@&{r}>" for r in config.APPROVER_ROLE_IDS)
        if not mentions and config.APPROVER_ID:
            mentions = f"<@{config.APPROVER_ID}>"
        send_options = dict(content=mentions if ctx.author.id not in config.SUPERUSER_IDS else None,
            embed=job_card(request), allowed_mentions=discord.AllowedMentions(
                roles=[discord.Object(id=r) for r in config.APPROVER_ROLE_IDS],
                users=[discord.Object(id=config.APPROVER_ID)] if config.APPROVER_ID else []))
        if ctx.interaction:
            # Slash attachments have no durable source message. Attach to the public card
            # now, so approval can refresh its URL days later without an interaction token.
            upload = discord.File(path, filename=library_filename)
            try:
                message = await thread.send(**send_options, file=upload)
            finally:
                upload.close()
            source_id, attachment = message.id, message.attachments[0]
        else:
            message = await thread.send(**send_options)
            source_id, attachment = ctx.message.id, a
        approval_registry.add(message.id, thread.id, thread.guild.id, ctx.author.id, library_filename,
            attachment.url, a.size, config.UPLOAD_FOLDER_NAME, source_message_id=source_id,
            attachment_id=attachment.id, submission_id=submission_id, printer_id=str(printer["id"]),
            printer_name=printer.get("name"), printer_model=printer.get("model"),
            original_filename=a.filename, library_filename=library_filename)
        cog = self.bot.get_cog("ApprovalsCog")
        await cog.refresh(message, approval_registry.get(message.id))
        if ctx.interaction:
            await ctx.send(f"Zgłoszenie zapisane: {message.jump_url}", ephemeral=True)
        if ctx.author.id in config.SUPERUSER_IDS:
            await cog.decide(message.id, thread.id, thread.guild, ctx.author.id, True)


async def setup(bot):
    await bot.add_cog(SubmissionCog(bot))

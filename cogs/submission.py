"""One durable card per submission, with legacy !print preserved."""
import discord
from discord.ext import commands
import config
import approval_registry
import maintenance
from cards import job_card
from utils import is_gcode_3mf, member_is_allowed, sanitize_folder_name


class SubmissionCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="print", aliases=["drukuj"], help="Dołącz jeden plik .gcode.3mf w wątku wydruku.")
    @commands.guild_only()
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def print_cmd(self, ctx):
        if maintenance.active():
            await ctx.send("Trwa aktualizacja bota. Spróbuj za chwilę.")
            return
        thread = ctx.channel
        if not isinstance(thread, discord.Thread) or thread.parent_id != config.FORUM_CHANNEL_ID:
            await ctx.send("Użyj `!print` w wątku forum przeznaczonego na wydruki.")
            return
        if not member_is_allowed(ctx.author, config.ALLOWED_ROLE_IDS):
            await ctx.send("Nie masz roli uprawniającej do zgłaszania wydruków.")
            return
        attachments = [a for a in ctx.message.attachments if is_gcode_3mf(a)]
        if len(attachments) != 1:
            await ctx.send("Dołącz dokładnie jeden plik `.gcode.3mf` do wiadomości `!print`.")
            return
        a = attachments[0]
        if a.size > config.MAX_FILE_SIZE_MB * 1048576:
            await ctx.send(f"Plik przekracza limit {config.MAX_FILE_SIZE_MB:.0f} MB.")
            return
        if not (config.APPROVER_ROLE_IDS or config.APPROVER_ID or ctx.author.id in config.SUPERUSER_IDS):
            await ctx.send("Nie skonfigurowano opiekuna wydruków. Skontaktuj się z administratorem.")
            return
        if any(r.get("source_message_id") == ctx.message.id for r in approval_registry.all_requests().values()):
            await ctx.send("Ta wiadomość ma już oczekujące zgłoszenie.")
            return
        request = dict(thread_id=thread.id, guild_id=thread.guild.id, user_id=ctx.author.id,
            filename=a.filename, size_bytes=a.size, state="pending")
        # Send without controls; persist before allowing any decision.
        mentions = " ".join(f"<@&{r}>" for r in config.APPROVER_ROLE_IDS)
        if not mentions and config.APPROVER_ID:
            mentions = f"<@{config.APPROVER_ID}>"
        message = await ctx.send(content=mentions if ctx.author.id not in config.SUPERUSER_IDS else None,
            embed=job_card(request), allowed_mentions=discord.AllowedMentions(
                roles=[discord.Object(id=r) for r in config.APPROVER_ROLE_IDS],
                users=[discord.Object(id=config.APPROVER_ID)] if config.APPROVER_ID else []))
        approval_registry.add(message.id, thread.id, thread.guild.id, ctx.author.id, a.filename,
            a.url, a.size, sanitize_folder_name(thread.name), source_message_id=ctx.message.id, attachment_id=a.id)
        cog = self.bot.get_cog("ApprovalsCog")
        await cog.refresh(message, approval_registry.get(message.id))
        if ctx.author.id in config.SUPERUSER_IDS:
            await cog.decide(message.id, thread.id, thread.guild, ctx.author.id, True)


async def setup(bot):
    await bot.add_cog(SubmissionCog(bot))

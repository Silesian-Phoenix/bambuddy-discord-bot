"""Printer notifications pulled directly from Bambuddy API, not webhooks."""
from discord.ext import commands
import config
from printer_notifier import IndependentNotifier


class PrinterNotificationsCog(commands.Cog):
    def __init__(self, notifier):
        self.notifier = notifier

    @commands.hybrid_command(name='powiadomienia',description='Sprawdź niezależny monitor API drukarek.')
    @commands.guild_only()
    async def diagnostic(self,ctx):
        await ctx.send(embed=self.notifier.diagnostic(),ephemeral=bool(ctx.interaction))

    async def cog_unload(self):
        await self.notifier.close()


async def setup(bot):
    notifier = IndependentNotifier(bot,config.FORUM_CHANNEL_ID)
    await bot.add_cog(PrinterNotificationsCog(notifier))
    notifier.start()

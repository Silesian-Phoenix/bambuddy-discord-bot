"""Printer notifications pulled directly from Bambuddy API, not webhooks."""
import discord
from discord.ext import commands
import config
import user_mapping
from cards import safe
from printer_notifier import IndependentNotifier


class PrinterNotificationsCog(commands.Cog):
    def __init__(self, notifier):
        self.notifier = notifier

    @commands.hybrid_command(name='powiadomienia',description='Sprawdź niezależny monitor API drukarek.')
    @commands.guild_only()
    async def diagnostic(self,ctx):
        await ctx.send(embed=self.notifier.diagnostic(),ephemeral=bool(ctx.interaction))

    @commands.hybrid_command(name='powiaz', description='Administrator: połącz login BambuBuddy z użytkownikiem Discord.')
    @discord.app_commands.describe(konto_bambuddy='Dokładny login użytkownika w BambuBuddy', osoba='Użytkownik Discord')
    @discord.app_commands.default_permissions(manage_guild=True)
    @commands.has_guild_permissions(manage_guild=True)
    @commands.guild_only()
    async def link_user(self, ctx, konto_bambuddy: str, osoba: discord.Member):
        try:
            user_mapping.put(konto_bambuddy, osoba.id)
        except (OSError, ValueError) as exc:
            await ctx.send(f'Nie zapisano mapowania: {safe(exc,300)}', ephemeral=bool(ctx.interaction))
            return
        await ctx.send(
            f'Połączono konto Bambuddy **{safe(konto_bambuddy,100)}** z <@{osoba.id}>. '
            'Zmiana działa od następnego powiadomienia.', ephemeral=bool(ctx.interaction),
            allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command(name='rozlacz', description='Administrator: usuń powiązanie konta BambuBuddy z Discordem.')
    @discord.app_commands.describe(konto_bambuddy='Dokładny login użytkownika w BambuBuddy')
    @discord.app_commands.default_permissions(manage_guild=True)
    @commands.has_guild_permissions(manage_guild=True)
    @commands.guild_only()
    async def unlink_user(self, ctx, konto_bambuddy: str):
        try:
            removed = user_mapping.remove(konto_bambuddy)
        except (OSError, ValueError) as exc:
            await ctx.send(f'Nie zmieniono mapowania: {safe(exc,300)}', ephemeral=bool(ctx.interaction))
            return
        text = ('Usunięto powiązanie dla **'+safe(konto_bambuddy,100)+'**.' if removed else
                'Nie znaleziono powiązania dla **'+safe(konto_bambuddy,100)+'**.')
        await ctx.send(text, ephemeral=bool(ctx.interaction))

    @commands.hybrid_command(name='powiazania', description='Administrator: pokaż mapowania kont BambuBuddy na Discord.')
    @discord.app_commands.default_permissions(manage_guild=True)
    @commands.has_guild_permissions(manage_guild=True)
    @commands.guild_only()
    async def list_links(self, ctx):
        try:
            mappings = user_mapping.all_mappings()
        except (OSError, ValueError) as exc:
            await ctx.send(f'Nie można odczytać mapowań: {safe(exc,300)}', ephemeral=bool(ctx.interaction))
            return
        lines = [f'**{safe(name,100)}** → <@{discord_id}>' for name, discord_id in sorted(mappings.items())]
        await ctx.send(('\n'.join(lines) or 'Brak mapowań.')[:3900], ephemeral=bool(ctx.interaction),
                       allowed_mentions=discord.AllowedMentions.none())

    async def cog_unload(self):
        await self.notifier.close()


async def setup(bot):
    user_mapping.load()
    notifier = IndependentNotifier(bot,config.FORUM_CHANNEL_ID)
    await bot.add_cog(PrinterNotificationsCog(notifier))
    notifier.start()

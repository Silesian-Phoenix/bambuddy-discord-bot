"""/klucz_api: członek rejestruje własny klucz API Bambuddy (tylko slash, odpowiedzi prywatne)."""
import logging

import discord
from discord import app_commands
from discord.ext import commands

import config
import user_keys
from cards import safe

log = logging.getLogger("bambuddy-bot")


class ApiKeysCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="klucz_api",
        description="Zarejestruj swój klucz API Bambuddy, aby Twoje wydruki były zapisywane na Ciebie.")
    @app_commands.describe(klucz="Klucz API z Twojego konta Bambuddy (Ustawienia → API Keys)")
    @app_commands.guild_only()
    async def register(self, interaction: discord.Interaction, klucz: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            username = await user_keys.verify(config.BAMBUDDY_URL, klucz, interaction.user.id)
            user_keys.put(interaction.user.id, klucz.strip(), username)
        except user_keys.KeyError_ as exc:
            await interaction.followup.send(f"❌ {exc}", ephemeral=True)
            return
        except (OSError, ValueError) as exc:
            log.warning("API key store failed: %s", type(exc).__name__)
            await interaction.followup.send("❌ Nie udało się zapisać klucza. Zgłoś to administratorowi.", ephemeral=True)
            return
        await interaction.followup.send(
            f"✅ Zapisano klucz konta **{safe(username, 100)}**. Kolejne zgłoszenia trafią do Bambuddy jako Twoje. "
            "Klucza nie wklejaj nigdzie indziej; w razie wycieku usuń go w Bambuddy i użyj `/klucz_api_usun`.",
            ephemeral=True)

    @app_commands.command(name="klucz_api_usun", description="Usuń swój klucz API Bambuddy z bota.")
    @app_commands.guild_only()
    async def unregister(self, interaction: discord.Interaction):
        try:
            removed = user_keys.remove(interaction.user.id)
        except (OSError, ValueError):
            await interaction.response.send_message("❌ Nie udało się usunąć klucza.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Usunięto Twój klucz. Kolejne zgłoszenia pójdą przez konto serwisowe bota." if removed
            else "Nie masz zapisanego klucza.", ephemeral=True)

    @app_commands.command(name="klucze_api", description="Administrator: kto ma zarejestrowany klucz API (bez kluczy).")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def list_keys(self, interaction: discord.Interaction):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Tylko dla administratorów.", ephemeral=True)
            return
        try:
            entries = user_keys.registered()
        except (OSError, ValueError):
            await interaction.response.send_message("❌ Nie można odczytać rejestru kluczy.", ephemeral=True)
            return
        lines = [f"<@{did}> → **{safe(name, 100)}**" for did, name in sorted(entries.items(), key=lambda e: e[1])]
        await interaction.response.send_message(
            ("\n".join(lines) or "Nikt nie zarejestrował klucza.")[:3900], ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(ApiKeysCog(bot))

"""Optional LAN event receiver; disabled until private settings are installed."""
from discord.ext import commands
from notification_relay import NotificationRelay, Outbox, read_settings


class NotificationsCog(commands.Cog):
    def __init__(self, relay):
        self.relay = relay

    async def cog_unload(self):
        await self.relay.close()


async def setup(bot):
    settings = read_settings()
    if settings is None:
        return
    relay = NotificationRelay(bot, settings, Outbox())
    await relay.start()
    try:
        await bot.add_cog(NotificationsCog(relay))
    except BaseException:
        await relay.close()
        raise

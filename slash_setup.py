"""Register this bot's commands in the guild owning its configured thread parent."""
import discord
import config


async def sync_commands(bot):
    parent = bot.get_channel(config.FORUM_CHANNEL_ID) or await bot.fetch_channel(config.FORUM_CHANNEL_ID)
    # FORUM_CHANNEL_ID is a legacy variable name. Existing installations also
    # use regular guild text channels with threads, which submission already supports.
    if not isinstance(parent, (discord.ForumChannel, discord.TextChannel)):
        raise ValueError(f"Configured thread parent must be a guild text/forum channel, got {type(parent).__name__}")
    guild = discord.Object(id=parent.guild.id)
    bot.tree.copy_global_to(guild=guild)
    synced = await bot.tree.sync(guild=guild)
    expected = {command.name for command in bot.tree.get_commands()}
    if {command.name for command in synced} != expected:
        raise RuntimeError("Incomplete slash command registration")
    return len(synced)


def pin_legacy_printers(approvals, jobs, catalog):
    by_id = {str(p["id"]):p for p in catalog}
    for registry, records in ((approvals, approvals.all_requests()), (jobs, jobs.all_jobs())):
        for key, record in records.items():
            before = dict(record)
            pid = str(record.get("printer_id") or config.PRINTER_ID)
            record["printer_id"] = pid
            printer = by_id.get(pid)
            if printer:
                record.update(printer_name=printer.get("name"), printer_model=printer.get("model"))
            if before != record:
                registry.put(key, record)

"""
Bot commands: !queue, !status, !printers, !pingbuddy
"""

import logging
import aiohttp
import discord
from discord.ext import commands

import config
import job_registry
from utils import printer_state_emoji

log = logging.getLogger("bambuddy-bot")


class CommandsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def bambuddy(self):
        return self.bot.bambuddy

    @commands.command(name="queue", help="Show the current print queue.")
    async def show_queue(self, ctx: commands.Context):
        try:
            queue = await self.bambuddy.get_queue(config.PRINTER_ID)
        except Exception as e:
            await ctx.send(f"❌ Could not fetch queue: `{e}`")
            return

        if not queue:
            await ctx.send(embed=discord.Embed(
                title="🖨️ Print Queue",
                description="The queue is empty! Submit a `.gcode.3mf` file to get started.",
                color=discord.Color.blurple(),
            ))
            return

        lines = []
        for i, item in enumerate(queue, 1):
            name = item.get("library_file_name", item.get("name", "Unknown"))
            job  = job_registry.get_for_queue_item(item)
            who  = f"<@{job['user_id']}>" if job else "unknown"
            lines.append(f"**{i}.** `{name}` — {who}")

        await ctx.send(embed=discord.Embed(
            title=f"🖨️ Print Queue ({len(queue)} job{'s' if len(queue) != 1 else ''})",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        ))

    @commands.command(name="cancel", help="Cancel a queued print job by its position number.")
    async def cancel_print(self, ctx: commands.Context, position: int = 0):
        if position < 1:
            await ctx.send(embed=discord.Embed(
                title="❌ Invalid Usage",
                description="Provide the queue position to cancel, e.g. `!cancel 2`.",
                color=discord.Color.red(),
            ))
            return

        try:
            queue = await self.bambuddy.get_queue(config.PRINTER_ID)
        except Exception as e:
            await ctx.send(f"❌ Could not fetch queue: `{e}`")
            return

        if position > len(queue):
            await ctx.send(embed=discord.Embed(
                title="❌ Invalid Position",
                description=f"The queue only has {len(queue)} item{'s' if len(queue) != 1 else ''}.",
                color=discord.Color.red(),
            ))
            return

        item    = queue[position - 1]
        item_id = str(item.get("id") or item.get("queue_id") or "")
        name    = item.get("library_file_name", item.get("name", "Unknown"))
        job     = job_registry.get_for_queue_item(item)

        is_admin = ctx.author.id in config.SUPERUSER_IDS or ctx.author.id == config.APPROVER_ID
        is_owner = job is not None and job["user_id"] == ctx.author.id

        log.info("Cancel requested by %s for queue item %s ('%s') at position %d", ctx.author, item_id, name, position)
        if not (is_admin or is_owner):
            await ctx.send(embed=discord.Embed(
                title="❌ Not Authorized",
                description="You can only cancel your own print jobs.",
                color=discord.Color.red(),
            ))
            return

        if not item_id:
            await ctx.send(embed=discord.Embed(
                title="❌ Cannot Cancel",
                description="Could not determine the queue item ID from Bambuddy's response.",
                color=discord.Color.red(),
            ))
            return

        try:
            await self.bambuddy.cancel_queue_item(item_id)
        except aiohttp.ClientResponseError as e:
            await ctx.send(embed=discord.Embed(
                title="❌ Cancel Failed",
                description=f"Bambuddy returned HTTP {e.status}.\n```{e.message}```",
                color=discord.Color.red(),
            ))
            return
        except Exception as e:
            await ctx.send(embed=discord.Embed(
                title="❌ Cancel Failed",
                description=f"```{e}```",
                color=discord.Color.red(),
            ))
            return

        # Mark the job as finished in the registry so notifications are suppressed
        if job:
            job["notified_start"]  = True
            job["notified_finish"] = True
            job_registry.save()

        await ctx.send(embed=discord.Embed(
            title="🗑️ Job Cancelled",
            description=f"`{name}` (position {position}) has been removed from the queue.",
            color=discord.Color.orange(),
        ))
        log.info("Queue item %s ('%s') cancelled by %s", item_id, name, ctx.author)

    @commands.command(name="status", help="Show the current printer status.")
    async def printer_status(self, ctx: commands.Context):
        try:
            status = await self.bambuddy.get_printer_status(config.PRINTER_ID)
        except Exception as e:
            await ctx.send(f"❌ Could not fetch printer status: `{e}`")
            return

        state = status.get("state", "unknown")
        embed = discord.Embed(
            title="🖨️ Printer Status",
            color=discord.Color.green() if state == "idle" else discord.Color.orange(),
        )
        embed.add_field(name="State", value=f"{printer_state_emoji(state)} {state.capitalize()}", inline=True)

        if filename := status.get("current_print"):
            embed.add_field(name="Current Print", value=f"`{filename}`", inline=True)
        if progress := status.get("progress"):
            embed.add_field(name="Progress", value=f"{progress}%", inline=True)
        if layer := status.get("layer_num"):
            total = status.get("total_layers", "?")
            embed.add_field(name="Layer", value=f"{layer} / {total}", inline=True)
        if remaining := status.get("remaining_time"):
            h, m = divmod(int(remaining), 60)
            embed.add_field(name="Time Remaining", value=f"{h}h {m}m", inline=True)

        embed.set_footer(text=f"Bambuddy • {config.BAMBUDDY_URL}")
        await ctx.send(embed=embed)

    @commands.command(name="printers", help="List all printers in Bambuddy.")
    async def list_printers(self, ctx: commands.Context):
        try:
            printers = await self.bambuddy.get_printers()
        except Exception as e:
            await ctx.send(f"❌ Could not fetch printers: `{e}`")
            return

        if not printers:
            await ctx.send("No printers found in Bambuddy.")
            return

        lines = []
        for p in printers:
            pid  = p.get("id", "?")
            name = p.get("name", "Unnamed")
            model = p.get("model", "")
            mark = "⭐ " if str(pid) == str(config.PRINTER_ID) else ""
            lines.append(f"{mark}**{name}** `id={pid}` {model}")

        embed = discord.Embed(
            title=f"🖨️ Printers ({len(printers)})",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="⭐ = currently configured printer")
        await ctx.send(embed=embed)

    @commands.command(name="clearplate", help="Clear the printer plate (approver/superuser only).")
    async def clear_plate(self, ctx: commands.Context):
        is_superuser = ctx.author.id in config.SUPERUSER_IDS
        is_approver  = ctx.author.id == config.APPROVER_ID
        if not (is_superuser or is_approver):
            await ctx.send(embed=discord.Embed(
                title="❌ Not Authorized",
                description="Only superusers or the approver can clear the plate.",
                color=discord.Color.red(),
            ))
            return

        try:
            await self.bambuddy.clear_plate(config.PRINTER_ID)
        except aiohttp.ClientResponseError as e:
            await ctx.send(embed=discord.Embed(
                title="❌ Clear Plate Failed",
                description=f"Bambuddy returned HTTP {e.status}.\n```{e.message}```",
                color=discord.Color.red(),
            ))
            return
        except Exception as e:
            await ctx.send(embed=discord.Embed(
                title="❌ Clear Plate Failed",
                description=f"```{e}```",
                color=discord.Color.red(),
            ))
            return

        await ctx.send(embed=discord.Embed(
            title="🧹 Plate Cleared",
            description=f"Clear-plate command sent to printer `{config.PRINTER_ID}`.",
            color=discord.Color.green(),
        ))
        log.info("Clear plate sent by %s", ctx.author)

    @commands.command(name="pingbuddy", help="Check if Bambuddy is reachable.")
    async def ping_bambuddy(self, ctx: commands.Context):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"{config.BAMBUDDY_URL}/health",
                    headers={"X-API-Key": config.BAMBUDDY_API_KEY},
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as resp:
                    if resp.status < 300:
                        await ctx.send(f"✅ Bambuddy is reachable at `{config.BAMBUDDY_URL}` (HTTP {resp.status})")
                    else:
                        await ctx.send(f"⚠️ Bambuddy responded with HTTP {resp.status}")
        except Exception as e:
            await ctx.send(f"❌ Cannot reach Bambuddy at `{config.BAMBUDDY_URL}`:\n```{e}```")


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CommandsCog(bot))

"""
Background printer monitor: polls Bambuddy on an interval and sends Discord
notifications when a tracked print job starts or finishes.
"""

import logging
import discord
from discord.ext import commands, tasks

import config
import job_registry

log = logging.getLogger("bambuddy-bot")


class MonitorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._prev_state: str = "unknown"
        self._active_job_fid: str | None = None
        job_registry.load()
        self.poll_printer_status.start()

    def cog_unload(self):
        self.poll_printer_status.cancel()

    @property
    def bambuddy(self):
        return self.bot.bambuddy

    # ── Poll loop ─────────────────────────────────────────────────────────────

    @tasks.loop(seconds=config.POLL_INTERVAL_SECONDS)
    async def poll_printer_status(self) -> None:
        try:
            status = await self.bambuddy.get_printer_status(config.PRINTER_ID)
        except Exception as e:
            log.warning("Printer poll failed: %s", e)
            return

        state = (status.get("state") or "unknown").lower()
        #log.info("Polled printer status: state=%s, current_print=%r", state, status.get("current_print"))
        current_file: str = status.get("current_print") or ""

        #print started
        if state == "running" and self._prev_state != "running":
            await self._on_print_started(current_file)

        #print ended
        elif self._prev_state == "running" and state != "running":
            await self._on_print_ended(state) 

        #elif self._prev_state == "running" and state == "errored":
        #    await self._on_print_failed(state)

        self._prev_state = state

    @poll_printer_status.before_loop
    async def _before_poll(self):
        await self.bot.wait_until_ready()

    # ── State-transition handlers ─────────────────────────────────────────────

    async def _on_print_started(self, current_file: str) -> None:
        log.info("Print started — Bambuddy current_print=%r", current_file)

        fid = job_registry.find_by_filename(current_file) if current_file else None

        if fid is None:
            # Bambuddy didn't return a matching filename — fall back to the
            # oldest queued job that hasn't been notified yet.
            fid = job_registry.find_next_unstarted()
            if fid:
                log.info(
                    "No filename match for %r — using next unstarted job %s as fallback",
                    current_file, fid,
                )

        if not fid:
            log.info("Printing started but registry has no unstarted jobs")
            return

        self._active_job_fid = fid
        job = job_registry.get(fid)
        if job and not job.get("notified_start"):
            try:
                await self._notify_started(job)
                job["notified_start"] = True
                job_registry.save()
                log.info("Sent start notification for job %s", fid)
            except Exception as e:
                log.warning("Failed to send start notification: %s", e)

    async def _on_print_ended(self, final_state: str) -> None:
        fid = self._active_job_fid
        self._active_job_fid = None

        if not fid:
            return
        job = job_registry.get(fid)
        if job and not job.get("notified_finish"):
            try:
                await self._notify_finished(job, final_state)
                job["notified_finish"] = True
                job_registry.save()
                log.info("Sent finish notification for job %s (state=%s)", fid, final_state)
            except Exception as e:
                log.warning("Failed to send finish notification: %s", e)
    
    # ── Discord notifications ─────────────────────────────────────────────────

    async def _get_thread(self, thread_id: int) -> discord.Thread | None:
        ch = self.bot.get_channel(thread_id)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(thread_id)
            except Exception:
                return None
        return ch if isinstance(ch, discord.Thread) else None

    async def _notify_started(self, job: dict) -> None:
        thread = await self._get_thread(job["thread_id"])
        if thread is None:
            return
        user_mention = f"<@{job['user_id']}>"
        embed = discord.Embed(
            title="🖨️ Print Started!",
            description=f"`{job['filename']}` is now printing.",
            color=discord.Color.yellow(),
        )
        embed.set_footer(text=f"Bambuddy • {config.BAMBUDDY_URL}")
        await thread.send(content=user_mention, embed=embed)

    async def _notify_finished(self, job: dict, final_state: str) -> None:
        thread = await self._get_thread(job["thread_id"])
        if thread is None:
            return
        user_mention = f"<@{job['user_id']}>"
        if final_state == "failed":
            embed = discord.Embed(
                title="❌ Print Error",
                description=f"`{job['filename']}` encountered an error on the printer.",
                color=discord.Color.red(),
            )
        else:
            embed = discord.Embed(
                title="✅ Print Finished!",
                description=f"`{job['filename']}` has finished printing!",
                color=discord.Color.green(),
            )
        embed.set_footer(text=f"Bambuddy • {config.BAMBUDDY_URL}")
        # content= is required so the @mention actually pings the user
        await thread.send(content=user_mention, embed=embed)
        


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MonitorCog(bot))

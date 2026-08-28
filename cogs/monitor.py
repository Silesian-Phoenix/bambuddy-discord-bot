"""Queue IDs are authoritative; printer pause/offline/idle can never imply success."""
import logging
import time
import discord
from discord.ext import commands, tasks
import config
import job_registry
import maintenance
from cards import job_card, safe
from job_details import cancellation_detail, timestamp
from printers import job_printer

log = logging.getLogger("bambuddy-bot")
TERMINAL = {"completed", "failed", "cancelled", "skipped"}


def display_state(item, telemetry):
    state = str(item.get("status", "")).lower()
    if state in TERMINAL:
        return state
    if state == "pending":
        return "queued"
    if state != "printing":
        return "unknown"
    if telemetry is None or telemetry.get("connected") is False:
        return "offline"
    printer = str(telemetry.get("state", "")).lower()
    if printer in ("pause", "paused"):
        return "paused"
    if printer in ("running", "printing"):
        return "printing"
    if printer in ("offline", "disconnected"):
        return "offline"
    return "unknown"  # Includes FINISH while the queue hasn't confirmed completion yet.


class MonitorCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._last_edit = {}
        self._signatures = {}
        self._last_state = {}
        self.poll_printer_status.start()

    def cog_unload(self):
        self.poll_printer_status.cancel()

    @tasks.loop(seconds=max(10, config.POLL_INTERVAL_SECONDS))
    async def poll_printer_status(self):
        try:
            await self.poll_once()
        except Exception as exc:
            # A malformed API reply or write failure must not silently kill the monitor.
            log.error("Monitor iteration failed: %s", type(exc).__name__)

    @poll_printer_status.before_loop
    async def before_poll(self):
        await self.bot.wait_until_ready()

    async def poll_once(self):
        if maintenance.active():
            return
        approvals = self.bot.get_cog("ApprovalsCog")
        if approvals and approvals._lock.locked():
            return  # A submission owns its card until the queue result is durably stored.
        jobs = {k:j for k,j in job_registry.all_jobs().items() if not j.get("notified_finish")}
        if not jobs:
            return
        devices = {}
        for pid in {job_printer(j) for j in jobs.values()}:
            try:
                telemetry = await self.bot.bambuddy.get_printer_status(pid)
            except Exception:
                telemetry = None
            try:
                pending = await self.bot.bambuddy.get_queue(pid)
                positions = {str(i["id"]): n for n,i in enumerate(pending, 1)}
            except Exception:
                positions = {}
            devices[pid] = (telemetry, positions)
        legacy_items = {}
        for key, job in jobs.items():
            try:
                pid = job_printer(job)
                telemetry, positions = devices[pid]
                if not job.get("queue_id"):
                    if pid not in legacy_items:
                        legacy_items[pid] = await self.bot.bambuddy.get_queue(pid, status=None)
                    job = job_registry.bind_legacy(key, legacy_items[pid])
                    if not job.get("queue_id"):
                        continue  # No guessing by filename, even for old jobs.
                try:
                    item = await self.bot.bambuddy.get_queue_item(job["queue_id"])
                    if str(item.get("id")) != str(job["queue_id"]) or str(item.get("printer_id")) != pid:
                        raise ValueError("Unexpected queue identity")
                    state = display_state(item, telemetry)
                except Exception:
                    item, state = {}, "unknown"
                job["position"] = positions.get(str(job["queue_id"]))
                for field in ("started_at", "completed_at"):
                    if field in item:
                        job[f"queue_{field}"] = item[field]
                for field in ("printer_name", "print_time_seconds", "filament_used_grams"):
                    if item.get(field) is not None:
                        job[field] = item[field]
                job["state"] = state
                await self.publish(key, job, telemetry)
            except Exception as exc:
                log.warning("Job %s update failed: %s", key, type(exc).__name__)

    async def publish(self, key, job, telemetry):
        state = job["state"]
        embed = job_card(job, telemetry=telemetry)
        signature = repr(embed.to_dict())
        now = time.monotonic()
        changed = signature != self._signatures.get(key)
        urgent = state != self._last_state.get(key) or state in TERMINAL
        if not urgent and (not changed or now - self._last_edit.get(key, 0) < 60):
            return
        thread = self.bot.get_channel(job["thread_id"]) or await self.bot.fetch_channel(job["thread_id"])
        if job.get("message_id"):
            try:
                message = await thread.fetch_message(job["message_id"])
            except discord.NotFound:
                message = await thread.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                job["message_id"] = message.id
            else:
                await message.edit(content=None, embed=embed, view=None,
                    allowed_mentions=discord.AllowedMentions.none())
        else:
            message = await thread.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            job["message_id"] = message.id
        if state in ("printing", "paused"):
            job["notified_start"] = True
        # Commit card identity before the notification, so a restart doesn't create another card.
        job_registry.put(key, job)
        if state in TERMINAL and not job.get("notified_finish"):
            text = {"completed": "wydruk zakończony", "failed": "wystąpił błąd wydruku",
                "cancelled": "wydruk anulowany", "skipped": "wydruk pominięty"}[state]
            if state == "cancelled":
                text = (f"**zadanie #{safe(job.get('queue_id', '?'), 30)} anulowane**\n"
                        f"Plik: **{safe(job.get('filename', 'Wydruk'), 200)}**\n"
                        f"Drukarka: **{safe(job.get('printer_name') or job_printer(job), 100)}**\n"
                        f"{cancellation_detail(job)}")
                cancelled_at = timestamp(job.get("queue_completed_at"))
                if cancelled_at is not None:
                    text += f"\nCzas zmiany: <t:{cancelled_at}:F>."
            await thread.send(f"<@{job['user_id']}> — {text}. {message.jump_url}",
                allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=job["user_id"])]))
            job["notified_finish"] = True
            job_registry.put(key, job)
        self._last_edit[key] = now
        self._signatures[key] = signature
        self._last_state[key] = state


async def setup(bot):
    await bot.add_cog(MonitorCog(bot))

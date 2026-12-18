"""Polish bounded embeds, without internal URLs or raw exceptions."""
import discord
from color_names import humanize_ams_text
from job_details import cancellation_detail, timestamp

STATES = {
    "pending": ("🟡 Czeka na zatwierdzenie", 0xF0B232),
    "processing": ("⏳ Przygotowywanie wydruku", 0x5865F2),
    "needs_filament_confirmation": ("🟠 Potwierdź zamianę filamentu", 0xF0B232),
    "retry": ("⚠️ Wymagane ponowienie", 0xF0B232),
    "uncertain": ("⚠️ Sprawdź kolejkę w Bambuddy", 0xF0B232),
    "queued": ("🔵 W kolejce", 0x5865F2),
    "printing": ("🖨️ Drukowanie", 0x5865F2),
    "paused": ("⏸️ Druk wstrzymany", 0xF0B232),
    "offline": ("⚠️ Brak połączenia z drukarką", 0xF0B232),
    "unknown": ("⚠️ Oczekiwanie na potwierdzenie stanu", 0xF0B232),
    "completed": ("✅ Druk zakończony", 0x248046),
    "failed": ("❌ Błąd wydruku", 0xDA373C),
    "cancelled": ("⚪ Zadanie anulowane", 0x747F8D),
    "skipped": ("⚪ Wydruk pominięty", 0x747F8D),
    "rejected": ("❌ Zgłoszenie odrzucone", 0xDA373C),
}


def safe(value, limit=200):
    return discord.utils.escape_markdown(discord.utils.escape_mentions(str(value)))[:limit]


def quote(text, limit=1000):
    """Bold block quote for embed fields (field values are capped at 1024 chars)."""
    lines = [line.strip() for line in safe(text, limit).splitlines() if line.strip()]
    return "\n".join(f"> **{line}**" for line in lines) or "> **Odrzucone przez opiekuna.**"


def duration(minutes):
    minutes = max(0, int(minutes))
    h, m = divmod(minutes, 60)
    return f"{h} godz. {m} min" if h else f"{m} min"


def job_card(job, state=None, detail=None, telemetry=None):
    state = state or job.get("state", "pending")
    title, color = STATES.get(state, STATES["unknown"])
    embed = discord.Embed(title=title, color=color,
        description=safe(job.get("filename", "Wydruk"), 250))
    if detail and state == "rejected":
        # Reason first and quoted, so it is the first thing the submitter sees.
        embed.add_field(name="📝 Powód odrzucenia", value=quote(detail), inline=False)
    elif detail:
        embed.description += "\n\n" + safe(detail, 1400)
    embed.add_field(name="Zgłaszający", value=f"<@{int(job['user_id'])}>")
    name = job.get("printer_name") or (f"Drukarka #{job['printer_id']}" if job.get("printer_id") else "Starsze zgłoszenie — drukarka z konfiguracji")
    if job.get("printer_model"):
        name += f" ({job['printer_model']})"
    embed.add_field(name="Drukarka", value=safe(name))
    if job.get("position") is not None and state == "queued":
        embed.add_field(name="Pozycja w kolejce", value=str(job["position"]))
    if job.get("size_bytes") is not None:
        embed.add_field(name="Plik", value=f"{job['size_bytes'] / 1048576:.2f} MB")
    if job.get("print_time_seconds") is not None:
        embed.add_field(name="Szacowany czas", value=duration(job["print_time_seconds"] / 60))
    if job.get("filament_used_grams") is not None:
        embed.add_field(name="Szacowane zużycie", value=f"{job['filament_used_grams']:.1f} g")
    if job.get("ams_text"):
        embed.add_field(name="Przypisanie AMS", value=safe(humanize_ams_text(job["ams_text"]), 1000), inline=False)
    if job.get("approved_by"):
        embed.add_field(name="Odrzucił(a)" if state == "rejected" else "Decyzja opiekuna",
            value=f"<@{int(job['approved_by'])}>")
    if telemetry and state in ("printing", "paused"):
        if isinstance(telemetry.get("progress"), (int, float)):
            p = max(0, min(100, int(telemetry["progress"])))
            embed.add_field(name="Postęp", value=f"{'█' * (p // 10)}{'░' * (10 - p // 10)} {p}%", inline=False)
        if telemetry.get("remaining_time") is not None:
            embed.add_field(name="Pozostało około", value=duration(telemetry["remaining_time"]))
    if state == "completed":
        embed.add_field(name="Odbiór", value="Poczekaj na ostygnięcie płyty. Jej opróżnienie potwierdza operator.", inline=False)
    if state == "cancelled":
        embed.add_field(name="Szczegóły anulowania", value=cancellation_detail(job), inline=False)
        cancelled_at = timestamp(job.get("queue_completed_at"))
        if cancelled_at is not None:
            embed.add_field(name="Czas zmiany w Bambuddy", value=f"<t:{cancelled_at}:F>", inline=False)
    embed.set_footer(text=f"BambuBuddy • zgłoszenie {job.get('message_id', 'archiwalne')}" +
        (f" • kolejka #{job['queue_id']}" if job.get("queue_id") else ""))
    return embed

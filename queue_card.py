"""Read-only queue presentation; live telemetry is separate from pending positions."""
import math
import time

from cards import safe, duration
from job_details import timestamp
import user_mapping


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) and result >= 0 else None


def current_activity(status):
    """Never infer an active print from a stale filename alone."""
    heading = "**Teraz drukuje**"
    if not isinstance(status, dict) or not status:
        return f"{heading}\n⚠️ Nie udało się odczytać stanu drukarki."
    state = str(status.get("state", "")).lower()
    if status.get("connected") is False or state == "offline":
        return f"{heading}\n⚠️ Drukarka offline — nie można potwierdzić bieżącego wydruku."
    if state in ("running", "printing", "pause", "paused"):
        paused = state in ("pause", "paused")
        heading = "**⏸️ Druk wstrzymany**" if paused else "**🖨️ Teraz drukuje**"
        filename = next((status.get(key) for key in ("current_print", "subtask_name", "gcode_file")
                         if isinstance(status.get(key), str) and status[key].strip()), "Nazwa pliku niedostępna")
        lines = [heading, safe(filename, 250)]
        if "system_username" in status:
            username = status["system_username"] or "autor nieznany"
            mapped = user_mapping.discord_id(username)
            if mapped:
                lines.append(f"**Użytkownik:** <@{mapped}> · Bambuddy: " + safe(username, 80))
            else:
                lines.append("**Użytkownik:** " + safe(username, 80))
        progress = number(status.get("progress"))
        remaining = number(status.get("remaining_time"))
        details = []
        if progress is not None and progress <= 100:
            details.append(f"Postęp: **{progress:g}%**")
        if remaining is not None:
            caption = "Szacowany czas druku do końca" if paused else "Pozostało około"
            details.append(f"{caption}: **{duration(remaining)}**")
        if details:
            lines.append(" · ".join(details))
        return "\n".join(lines)
    if state in ("idle", "finish", "finished", "completed"):
        message = "Brak bieżącego wydruku."
        if status.get("awaiting_plate_clear"):
            message += " Drukarka czeka na opróżnienie płyty przez operatora."
        return f"{heading}\n{message}"
    if state in ("failed", "error"):
        return f"{heading}\n⚠️ Drukarka zgłasza błąd. Sprawdź jej stan w Bambuddy."
    return f"{heading}\n⚠️ Nie można potwierdzić bieżącego wydruku (stan: {safe(state or 'nieznany', 60)})."


def queue_estimate(status, queue, *, now=None):
    """Earliest finish of all known jobs, never a promise of a physically empty bed."""
    heading = "**Szacowane zakończenie kolejki**"
    if not isinstance(queue, list) or not isinstance(status, dict):
        return f"{heading}\nBrak pełnych danych do wyliczenia."
    state = str(status.get("state", "")).lower()
    idle = state in ("idle", "finish", "finished", "completed")
    active = state in ("running", "printing", "pause", "paused")
    if status.get("connected") is False or not (idle or active):
        return f"{heading}\nNie można oszacować — brak wiarygodnego stanu drukarki."
    remaining = number(status.get("remaining_time")) if active else 0
    durations = [number(item.get("print_time_seconds")) for item in queue]
    missing = sum(v is None or v == 0 for v in durations)
    if remaining is None or missing:
        reason = "Brak czasu pozostałego bieżącego wydruku." if remaining is None else f"Brak czasu druku dla {missing} oczekujących zadań."
        return f"{heading}\n{reason} Nie podaję niepełnego szacunku jako godziny końca."
    if idle and not queue:
        suffix = " Płyta nadal wymaga opróżnienia przez operatora." if status.get("awaiting_plate_clear") else " Nie potwierdza to fizycznie pustej płyty."
        return f"{heading}\nBrak aktywnego wydruku i oczekujących zadań." + suffix
    total_seconds = remaining * 60 + sum(durations)
    if not math.isfinite(total_seconds):
        return f"{heading}\nNieprawidłowe dane czasu — nie można wyliczyć godziny końca."
    total = duration(math.ceil(total_seconds / 60))
    blockers = []
    if state in ("pause", "paused"):
        blockers.append("wznowienia wydruku")
    if any(item.get("manual_start") for item in queue):
        blockers.append("ręcznego startu zadania")
    if any(item.get("waiting_reason") or item.get("require_previous_success") for item in queue):
        blockers.append("spełnienia warunków kolejki")
    if any("printer_id" in item and item["printer_id"] is None for item in queue):
        blockers.append("przydziału zadań do drukarki")
    if blockers:
        return f"{heading}\nSam druk: około **{total}**. Godzina końca zależy od " + ", ".join(blockers) + "."
    now = time.time() if now is None else now
    end = now + remaining * 60
    for item, seconds in zip(queue, durations):
        if item.get("scheduled_time"):
            scheduled = timestamp(item["scheduled_time"])
            if scheduled is None:
                return f"{heading}\nSam druk: około **{total}**. Nie można odczytać terminu startu zadania."
            end = max(end, scheduled)
        end += seconds
    wait = duration(math.ceil((end - now) / 60))
    return (f"{heading}\nNajwcześniej około **<t:{math.ceil(end)}:F>** (za {wait}).\n"
            "Bieżący wydruk + wszystkie oczekujące, przy obecnej kolejności. "
            "Bez czasu chłodzenia, opróżniania płyt i innych przerw operatora.")

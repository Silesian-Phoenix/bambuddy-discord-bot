"""Read-only queue presentation; live telemetry is separate from pending positions."""
import math

from cards import safe, duration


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

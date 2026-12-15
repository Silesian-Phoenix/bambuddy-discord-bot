"""Presentation metadata, without inventing an API user or cancellation actor."""
from datetime import datetime, timezone


def discord_upload_name(filename):
    name = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c if c.isprintable() else "_" for c in name)
    if name.startswith("[Discord] "):
        name = name[len("[Discord] "):]
    suffix = ".gcode.3mf"
    stem = name[:-len(suffix)] if name.lower().endswith(suffix) else name
    # Leave space for prefix/suffix in common 255-byte filesystem name limits.
    stem = stem.encode("utf-8")[:220].decode("utf-8", errors="ignore")
    return f"[Discord] {stem}{suffix}"


def timestamp(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(parsed.replace(tzinfo=timezone.utc).timestamp() if parsed.tzinfo is None else parsed.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def cancellation_detail(job):
    if "queue_started_at" in job and job["queue_started_at"] is None and not job.get("notified_start"):
        text = "Anulowano oczekujące zadanie przed rozpoczęciem druku."
    elif job.get("queue_started_at") or job.get("notified_start"):
        text = "Bambuddy oznaczyło rozpoczęte zadanie jako anulowane."
    else:
        text = "Bambuddy potwierdziło anulowanie zadania; brak danych o rozpoczęciu druku."
    return text + " Zmiana pochodzi z kolejki Bambuddy (panel WWW lub API). API nie podaje osoby anulującej ani powodu."

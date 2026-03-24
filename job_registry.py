"""
Persists print job metadata to jobs.json so the bot can send start/finish
notifications even after a restart.

Schema per entry (keyed by file_id string):
    {
        "thread_id":        int,
        "guild_id":         int,
        "user_id":          int,
        "filename":         str,
        "notified_start":   bool,
        "notified_finish":  bool,
    }
"""

import json
import logging
from pathlib import Path

log = logging.getLogger("bambuddy-bot")

JOBS_FILE = Path(__file__).parent / "jobs.json"

# { file_id: job_dict }
_registry: dict[str, dict] = {}


def load() -> None:
    global _registry
    if JOBS_FILE.exists():
        try:
            with open(JOBS_FILE) as f:
                _registry = json.load(f)
            log.info("Loaded %d job(s) from %s", len(_registry), JOBS_FILE)
        except Exception as e:
            log.warning("Could not load jobs file: %s", e)


def save() -> None:
    try:
        with open(JOBS_FILE, "w") as f:
            json.dump(_registry, f, indent=2)
    except Exception as e:
        log.warning("Could not save jobs file: %s", e)


def register(file_id: str, thread_id: int, guild_id: int, user_id: int, filename: str) -> None:
    _registry[str(file_id)] = {
        "thread_id": thread_id,
        "guild_id": guild_id,
        "user_id": user_id,
        "filename": filename,
        "notified_start": False,
        "notified_finish": False,
    }
    save()
    log.info("Registered job file_id=%s filename=%s", file_id, filename)


def get(file_id: str) -> dict | None:
    return _registry.get(str(file_id))


def _stem(filename: str) -> str:
    """Return the base filename with all extensions stripped, lowercased."""
    return Path(filename).name.lower().split(".")[0]


def find_by_filename(filename: str) -> str | None:
    """Return the file_id for the first unfinished job whose filename matches.

    Compares stems only (strips all extensions) so that Bambuddy returning
    e.g. 'myprint' still matches a stored filename of 'myprint.gcode.3mf'.
    """
    if not filename:
        return None
    candidate = _stem(filename)
    for fid, job in _registry.items():
        if _stem(job["filename"]) == candidate and not job.get("notified_finish"):
            return fid
    return None


def get_for_queue_item(item: dict) -> dict | None:
    """Return the registry job for a Bambuddy queue item dict, or None."""
    file_id = str(item.get("library_file_id") or item.get("file_id") or "")
    return _registry.get(file_id) if file_id else None


def find_next_unstarted() -> str | None:
    """Return the file_id of the oldest job not yet notified of start.

    Used as a fallback when Bambuddy's current_print field is absent or doesn't
    match any registered filename.
    """
    for fid, job in _registry.items():
        if not job.get("notified_start") and not job.get("notified_finish"):
            return fid
    return None

"""
Persists pending print-approval requests to approvals.json.

Each entry is keyed by the str(message_id) of the approval-request message
the bot posted, so we can look it up when the approver reacts.

Schema per entry:
    {
        "thread_id":      int,
        "guild_id":       int,
        "user_id":        int,    # submitter
        "filename":       str,
        "attachment_url": str,    # Discord CDN URL — re-downloaded on approval
        "size_bytes":     int,
        "folder_name":    str,
    }
"""

import json
import logging
from pathlib import Path

log = logging.getLogger("bambuddy-bot")

APPROVALS_FILE = Path(__file__).parent / "approvals.json"

_pending: dict[str, dict] = {}  # keyed by str(message_id)


def load() -> None:
    global _pending
    if APPROVALS_FILE.exists():
        try:
            with open(APPROVALS_FILE) as f:
                _pending = json.load(f)
            log.info("Loaded %d pending approval(s) from %s", len(_pending), APPROVALS_FILE)
        except Exception as e:
            log.warning("Could not load approvals file: %s", e)


def save() -> None:
    try:
        with open(APPROVALS_FILE, "w") as f:
            json.dump(_pending, f, indent=2)
    except Exception as e:
        log.warning("Could not save approvals file: %s", e)


def add(
    message_id: int,
    thread_id: int,
    guild_id: int,
    user_id: int,
    filename: str,
    attachment_url: str,
    size_bytes: int,
    folder_name: str,
) -> None:
    _pending[str(message_id)] = {
        "thread_id":      thread_id,
        "guild_id":       guild_id,
        "user_id":        user_id,
        "filename":       filename,
        "attachment_url": attachment_url,
        "size_bytes":     size_bytes,
        "folder_name":    folder_name,
    }
    save()
    log.info("Stored approval request message_id=%s filename=%s", message_id, filename)


def get(message_id: int) -> dict | None:
    return _pending.get(str(message_id))


def remove(message_id: int) -> None:
    _pending.pop(str(message_id), None)
    save()

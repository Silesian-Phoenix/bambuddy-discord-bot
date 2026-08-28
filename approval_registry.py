"""Pending decisions, including interrupted/ambiguous submissions. Legacy compatible."""
from pathlib import Path
from copy import deepcopy
import storage

APPROVALS_FILE = Path(__file__).parent / "approvals.json"
_pending: dict[str, dict] = {}


def load():
    global _pending
    _pending = storage.read(APPROVALS_FILE)


def save():
    storage.write(APPROVALS_FILE, _pending)


def all_requests():
    return deepcopy(_pending)


def get(message_id):
    value = _pending.get(str(message_id))
    return deepcopy(value) if value is not None else None


def put(message_id, request):
    global _pending
    updated = deepcopy(_pending)
    updated[str(message_id)] = deepcopy(request)
    storage.write(APPROVALS_FILE, updated)
    _pending = updated


def add(message_id, thread_id, guild_id, user_id, filename, attachment_url,
        size_bytes, folder_name, **extra):
    put(message_id, dict(thread_id=thread_id, guild_id=guild_id, user_id=user_id,
        filename=filename, attachment_url=attachment_url, size_bytes=size_bytes,
        folder_name=folder_name, state="pending", message_id=message_id, **extra))


def remove(message_id):
    global _pending
    updated = deepcopy(_pending)
    updated.pop(str(message_id), None)
    storage.write(APPROVALS_FILE, updated)
    _pending = updated

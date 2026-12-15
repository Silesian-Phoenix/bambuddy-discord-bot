"""Local Bambuddy username -> Discord user ID mapping with safe hot reload."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import tempfile


log = logging.getLogger("bambuddy-bot")
MAPPINGS_FILE = Path(__file__).with_name("user_mappings.json")
_mappings: dict[str, int] = {}
_stamp: tuple[int, int] | None = None
_bad_stamp: tuple[int, int] | None = None


def normalize(username: str) -> str:
    value = str(username or "").strip()
    if not value or len(value) > 100 or any(ord(char) < 32 for char in value):
        raise ValueError("Login BambuBuddy jest pusty albo nieprawidłowy.")
    return value.casefold()


def _file_stamp() -> tuple[int, int] | None:
    if not MAPPINGS_FILE.exists():
        return None
    if MAPPINGS_FILE.is_symlink() or not MAPPINGS_FILE.is_file():
        raise ValueError("Plik mapowań musi być zwykłym plikiem.")
    stat = MAPPINGS_FILE.stat()
    return stat.st_mtime_ns, stat.st_size


def _read() -> dict[str, int]:
    if not MAPPINGS_FILE.exists():
        return {}
    if MAPPINGS_FILE.is_symlink() or not MAPPINGS_FILE.is_file():
        raise ValueError("Plik mapowań musi być zwykłym plikiem.")
    raw = json.loads(MAPPINGS_FILE.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Plik mapowań musi zawierać obiekt JSON.")
    result: dict[str, int] = {}
    for username, discord_id in raw.items():
        key = normalize(username)
        if isinstance(discord_id, bool) or not str(discord_id).isdigit():
            raise ValueError(f"Nieprawidłowe ID Discord dla konta {username!r}.")
        value = int(discord_id)
        if value <= 0:
            raise ValueError(f"Nieprawidłowe ID Discord dla konta {username!r}.")
        if key in result:
            raise ValueError(f"Powtórzony login BambuBuddy: {username!r}.")
        result[key] = value
    return result


def load(*, force: bool = False) -> dict[str, int]:
    global _mappings, _stamp, _bad_stamp
    stamp = _file_stamp()
    if not force and stamp == _stamp:
        return dict(_mappings)
    loaded = _read()
    _mappings = loaded
    _stamp = stamp
    _bad_stamp = None
    return dict(_mappings)


def discord_id(username: str | None) -> int | None:
    global _bad_stamp
    try:
        load()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        try:
            stamp = _file_stamp()
        except (OSError, ValueError):
            stamp = (-1, -1)
        if stamp != _bad_stamp:
            log.warning("User mapping reload failed: %s", type(exc).__name__)
            _bad_stamp = stamp
    try:
        key = normalize(username or "")
    except ValueError:
        return None
    return _mappings.get(key)


def username_for(discord_user_id) -> str | None:
    """Login Bambuddy powiązany z danym użytkownikiem Discorda (odwrotność discord_id)."""
    try:
        mappings = load()
    except (OSError, ValueError, json.JSONDecodeError):
        mappings = dict(_mappings)
    try:
        wanted = int(discord_user_id)
    except (TypeError, ValueError):
        return None
    matches = sorted(name for name, did in mappings.items() if did == wanted)
    return matches[0] if len(matches) == 1 else None


def _write(values: dict[str, int]) -> None:
    if MAPPINGS_FILE.is_symlink():
        raise ValueError("Plik mapowań nie może być dowiązaniem.")
    payload = {key: str(value) for key, value in sorted(values.items())}
    fd, temporary = tempfile.mkstemp(prefix=MAPPINGS_FILE.name + ".", suffix=".tmp", dir=MAPPINGS_FILE.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, MAPPINGS_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def put(username: str, discord_user_id: int) -> None:
    current = load(force=True)
    current[normalize(username)] = int(discord_user_id)
    _write(current)
    load(force=True)


def remove(username: str) -> bool:
    current = load(force=True)
    removed = current.pop(normalize(username), None) is not None
    if removed:
        _write(current)
        load(force=True)
    return removed


def all_mappings() -> dict[str, int]:
    return load(force=True)

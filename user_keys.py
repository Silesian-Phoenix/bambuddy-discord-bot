"""Klucze API Bambuddy członków koła (wariant B rozliczalności).

Każdy członek sam rejestruje swój klucz komendą /klucz_api. Bot wysyła wtedy jego
pliki i zadania do kolejki tym kluczem, więc Bambuddy zapisuje go jako autora.
Osoby bez klucza idą przez klucz z BAMBUDDY_API_KEY (konto serwisowe bota).

Plik user_api_keys.json zawiera sekrety: tylko na serwerze, poza Git, tryb 0600.
"""
from __future__ import annotations

import time
from pathlib import Path

import storage
import user_mapping
from bambuddy_client import BambuddyClient

KEYS_FILE = Path(__file__).with_name("user_api_keys.json")
REQUIRED_PERMISSIONS = ("library:upload", "queue:create")


class KeyError_(ValueError):
    """Powód odrzucenia klucza, gotowy do pokazania użytkownikowi."""


def _all() -> dict:
    return storage.read(KEYS_FILE)


def get(discord_id) -> dict | None:
    return _all().get(str(discord_id))


def put(discord_id, key: str, username: str) -> None:
    data = _all()
    data[str(discord_id)] = dict(key=key, username=username, registered_at=int(time.time()))
    storage.write(KEYS_FILE, data)  # mkstemp → 0600, os.replace zachowuje tryb


def remove(discord_id) -> bool:
    data = _all()
    removed = data.pop(str(discord_id), None) is not None
    if removed:
        storage.write(KEYS_FILE, data)
    return removed


def registered() -> dict[str, str]:
    """Discord ID → login Bambuddy, bez sekretów."""
    return {did: entry.get("username", "?") for did, entry in _all().items()}


async def verify(base_url: str, key: str, discord_id: int) -> str:
    """Sprawdza klucz w Bambuddy. Zwraca login właściciela albo rzuca KeyError_."""
    key = (key or "").strip()
    if not key or len(key) > 200 or any(c.isspace() for c in key):
        raise KeyError_("To nie wygląda na klucz API Bambuddy.")
    try:
        me = await BambuddyClient(base_url, key).get_me()
    except Exception:
        raise KeyError_("Bambuddy nie przyjęło tego klucza. Sprawdź, czy jest aktywny, i wklej go ponownie.")
    username = str(me.get("username") or "")
    if not username:
        raise KeyError_("Klucz nie ma właściciela w Bambuddy. Utwórz nowy klucz na swoim koncie.")
    if user_mapping.discord_id(username) != int(discord_id):
        raise KeyError_(
            f"Klucz należy do konta **{username}**, które nie jest powiązane z Tobą. "
            "Użyj klucza ze swojego konta albo poproś administratora o `/powiaz`.")
    missing = [p for p in REQUIRED_PERMISSIONS if p not in set(me.get("permissions") or [])]
    if missing:
        raise KeyError_(
            f"Klucz nie ma uprawnień: {', '.join(missing)}. Utwórz klucz z opcjami "
            "„Add to queue” i „Manage library” albo poproś o odpowiednią grupę.")
    return username


def client_for(discord_id, default: BambuddyClient) -> tuple[BambuddyClient, str | None]:
    """Klient z kluczem autora zgłoszenia albo domyślny (konto serwisowe)."""
    entry = get(discord_id) if discord_id is not None else None
    if not entry or not entry.get("key"):
        return default, None
    return BambuddyClient(default.base_url, entry["key"]), entry.get("username")

"""Resolve an explicit user choice to an immutable Bambuddy printer ID."""
import asyncio
import time
import discord
from discord.ext import commands
import config


class PrinterSelectionError(commands.BadArgument):
    pass


def select(printers, query):
    query = str(query or "").strip().casefold()
    if not query:
        raise PrinterSelectionError("Wybierz drukarkę z listy lub podaj jej nazwę/model z Bambuddy.")
    # Explicit IDs, then exact names, then unambiguous models. Never guess a partial match.
    for field in ("id", "name", "model"):
        matches = [p for p in printers if str(p.get(field, "")).strip().casefold() == query]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(f"{p.get('name', '?')} (ID {p['id']})" for p in matches)
            raise PrinterSelectionError(f"Wybór jest niejednoznaczny: {names[:500]}. Wybierz konkretne urządzenie.")
    raise PrinterSelectionError("Nie znaleziono drukarki. Wybierz podpowiedź lub sprawdź /drukarki.")


def label(printer):
    name = str(printer.get("name") or f"Drukarka #{printer['id']}")
    model = str(printer.get("model") or "")
    return f"{name} ({model})" if model else name


def job_printer(job):
    # Existing jobs are explicitly pinned to their old configured device on migration.
    return str(job.get("printer_id") or config.PRINTER_ID)


class PrinterDirectory:
    def __init__(self, client):
        self.client = client
        self._cache = []
        self._updated = 0

    async def resolve(self, query):
        return select(await self.client.get_printers(), query)

    async def choices(self, current):
        try:
            if not self._cache or time.monotonic() - self._updated > 30:
                self._cache = await asyncio.wait_for(self.client.get_printers(), timeout=2)
                self._updated = time.monotonic()
        except Exception:
            return []
        text = current.strip().casefold()
        return [discord.app_commands.Choice(name=label(p)[:100], value=str(p["id"]))
            for p in self._cache if text in f"{p.get('name','')} {p.get('model','')} {p['id']}".casefold()][:25]


async def printer_autocomplete(interaction, current: str):
    return await interaction.client.printers.choices(current)

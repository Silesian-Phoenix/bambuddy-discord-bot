"""Durable submission state machine. Never retry an ambiguous queue POST."""
import hashlib
import json
import logging
import tempfile
from pathlib import Path
import aiohttp

import approval_registry
import job_registry
import config
from cards import job_card
from utils import download_url, build_ams_mapping
from printers import job_printer, select
from color_names import color_description
from job_details import discord_upload_name
import user_keys
import user_mapping

log = logging.getLogger("bambuddy-bot")


async def edit_card(message, request, detail=None, view=None):
    await message.edit(content=None, embed=job_card(request, detail=detail), view=view)


def remember(request, **changes):
    request.update(changes)
    approval_registry.put(request["message_id"], request)


async def fail(message, request, text):
    remember(request, state="retry", detail=text)
    await edit_card(message, request, text)


async def attachment_url(thread, request):
    # Re-fetch signed Discord attachment URLs instead of caching them indefinitely.
    if request.get("source_message_id"):
        source = await thread.fetch_message(request["source_message_id"])
        attachment = next((a for a in source.attachments if a.id == request["attachment_id"]), None)
        if attachment is None:
            raise ValueError("Source attachment removed")
        return attachment.url
    return request["attachment_url"]  # compatibility with pre-upgrade requests


def upload_folder(request, author_login=None):
    """Katalog w bibliotece Bambuddy: login autora (np. `mnowak`), a bez powiązania wspólny `Discord`."""
    return author_login or user_mapping.username_for(request.get("user_id")) or config.UPLOAD_FOLDER_NAME


def mapping_details(required, slots):
    mapping, info, error = build_ams_mapping(required, slots)
    if error or len(mapping) != len(required) or not mapping:
        raise ValueError("Missing material or incomplete mapping")
    def rgb(value):
        value = str(value or "").lstrip("#").upper()[:6]
        return value if len(value) == 6 and all(c in "0123456789ABCDEF" for c in value) else None
    changed = any(rgb(i["required_color"]) is None or
        rgb(i["required_color"]) != rgb(i["actual_color"]) for i in info)
    lines = [f"Slot {slot + 1}: {item['actual_type']} — {color_description(item['actual_color'])}"
        f"\nPlik: {color_description(item['required_color'])}" for slot, item in zip(mapping, info)]
    fingerprint = hashlib.sha256(json.dumps([mapping, info], sort_keys=True).encode()).hexdigest()
    return mapping, "\n".join(lines), changed, fingerprint


def store_queued(request, item):
    qid = item.get("id")
    if qid is None:
        raise ValueError("Queue response missing ID")
    if str(item.get("printer_id")) != job_printer(request) or str(item.get("library_file_id")) != str(request["file_id"]):
        raise ValueError("Queue response identity mismatch")
    # Do not copy signed attachment URLs into the job history.
    job = {k: v for k, v in request.items() if k not in
        ("attachment_url", "queue_baseline", "detail", "ams_fingerprint")}
    job.update(queue_id=str(qid), state="queued", notified_start=False, notified_finish=False)
    for field in ("printer_name", "print_time_seconds", "filament_used_grams"):
        if item.get(field) is not None:
            job[field] = item[field]
    job_registry.put(request["message_id"], job)
    approval_registry.remove(request["message_id"])
    return job


async def reconcile(bambuddy, request):
    """Recover a lost POST response without issuing another POST."""
    existing = job_registry.get(request["message_id"])
    if existing and existing.get("queue_id"):
        approval_registry.remove(request["message_id"])
        return existing
    if "queue_baseline" not in request or not request.get("file_id"):
        return None
    items = await bambuddy.get_queue(job_printer(request), status=None)
    matches = [i for i in items if str(i["id"]) not in request["queue_baseline"]
        and str(i.get("library_file_id")) == str(request["file_id"])
        and str(i.get("printer_id")) == job_printer(request)]
    if len(matches) == 1:
        return store_queued(request, matches[0])
    return None


async def run(bambuddy, request, thread, message, confirm_filament=False):
    """Return queued/retry/needs_filament_confirmation/uncertain, with durable state."""
    if request.get("state") in ("queue_submitting", "uncertain"):
        try:
            job = await reconcile(bambuddy, request)
        except Exception as exc:
            log.warning("Queue reconciliation failed: %s", type(exc).__name__)
            job = None
        if job:
            await edit_card(message, job)
            return "queued"
        remember(request, state="uncertain", detail="Nie ponawiam wysłania, aby nie zdublować wydruku. Sprawdź kolejkę w Bambuddy; przycisk ponowi wyłącznie odczyt.")
        await edit_card(message, request, request["detail"])
        return "uncertain"

    previous_fingerprint = request.get("ams_fingerprint") if confirm_filament else None
    # Wariant B: plik i zadanie trafiają do Bambuddy kluczem autora zgłoszenia, jeśli go zarejestrował.
    author, author_login = user_keys.client_for(request.get("user_id"), bambuddy)
    try:
        printer = select(await bambuddy.get_printers(), job_printer(request))
    except Exception:
        await fail(message, request, "Wybrana drukarka jest niedostępna lub została usunięta z Bambuddy. Nie przełączam zadania na inne urządzenie.")
        return "retry"
    remember(request, printer_id=str(printer["id"]), printer_name=printer.get("name"), printer_model=printer.get("model"))
    remember(request, state="processing", detail=None)
    await edit_card(message, request, "Pobieranie pliku i sprawdzanie AMS…")
    if not request.get("file_id"):
        try:
            url = await attachment_url(thread, request)
            with tempfile.TemporaryDirectory() as tmp:
                path = str(Path(tmp) / "upload.gcode.3mf")
                await download_url(url, path)
                # Also applies to old pending requests that have not uploaded yet.
                # Existing file_id values are reused; no old files are moved.
                # Każdy autor ma własny katalog w katalogu głównym biblioteki; bot tworzy go, gdy go brak.
                folder_name = upload_folder(request, author_login)
                folder = await bambuddy.get_or_create_folder(folder_name)
                # New requests carry the validated policy name; legacy ones keep the old prefix.
                library_filename = request.get("library_filename") or discord_upload_name(request["filename"])
                uploaded = await author.upload_file(path, library_filename, folder_id=folder)
                fid = uploaded.get("id") or uploaded.get("file_id")
                if fid is None:
                    raise ValueError("Upload response missing ID")
                remember(request, file_id=str(fid), folder_name=folder_name,
                         library_filename=library_filename, source="discord",
                         bambuddy_author=author_login)
        except Exception as exc:
            log.warning("Download/upload failed for card %s: %s", request["message_id"], type(exc).__name__)
            await fail(message, request, "Nie udało się pobrać lub przesłać pliku. Możesz ponowić; jeżeli usunięto załącznik, zgłoś plik ponownie.")
            return "retry"

    try:
        slots = await bambuddy.get_ams_filaments(job_printer(request))
        required = await bambuddy.get_file_filaments(request["file_id"])
        if not slots or not required:
            raise ValueError("No verifiable filament data")
        missing = sorted({r.get("type", "").upper() for r in required if r.get("type") and
            r["type"].strip().casefold() not in {s.get("type", "").strip().casefold() for s in slots}})
        if missing:
            await fail(message, request, f"Na drukarce {request['printer_name']} brakuje w AMS: {', '.join(missing)}. Plik nie trafił do kolejki. Uzupełnij materiał albo odrzuć zgłoszenie i wybierz inną zgodną drukarkę.")
            return "retry"
        mapping, text, changed, fingerprint = mapping_details(required, slots)
        remember(request, ams_text=text, ams_fingerprint=fingerprint)
    except Exception as exc:
        log.warning("AMS verification failed for card %s: %s", request["message_id"], type(exc).__name__)
        await fail(message, request, "Nie można potwierdzić zgodności materiału AMS. Sprawdź filamenty i ponów. Plik nie został dodany do kolejki.")
        return "retry"
    if changed and previous_fingerprint != fingerprint:
        remember(request, state="needs_filament_confirmation", detail="Kolor różni się od pliku lub nie jest znany. Sprawdź przypisanie poniżej i świadomie potwierdź zamianę.")
        await edit_card(message, request, request["detail"])
        return "needs_filament_confirmation"

    try:
        items = await bambuddy.get_queue(job_printer(request), status=None)
        remember(request, queue_baseline=[str(i["id"]) for i in items], state="queue_submitting")
    except Exception as exc:
        log.warning("Could not persist queue intent: %s", type(exc).__name__)
        await fail(message, request, "Nie udało się przygotować bezpiecznego zapisu kolejki. Nic nie wysłano; możesz ponowić.")
        return "retry"
    try:
        remember(request, bambuddy_author=author_login)
        item = await author.add_to_queue(job_printer(request), request["file_id"],
            request["filename"], ams_mapping=mapping)
        job = store_queued(request, item)
    except Exception as exc:
        # Even a server error can occur after the operation committed. Never POST again.
        log.warning("Ambiguous queue submission for card %s: %s", request["message_id"], type(exc).__name__)
        if isinstance(exc, aiohttp.ClientResponseError) and exc.status in (400, 401, 403, 404, 405, 413, 415, 422):
            await fail(message, request, f"Bambuddy odrzuciło dodanie do kolejki (HTTP {exc.status}). Popraw przyczynę i ponów.")
            return "retry"
        remember(request, state="uncertain", detail="Nie potwierdzono wyniku wysłania. Nie dodawaj pliku ponownie; sprawdź kolejkę lub użyj przycisku Sprawdź wynik.")
        await edit_card(message, request, request["detail"])
        return "uncertain"
    await edit_card(message, job)
    return "queued"

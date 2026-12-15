"""Authenticated LAN webhook -> durable outbox -> bot-owned Discord messages.

Bambuddy remains the event detector, preserving its alarms and notification
preferences. No printer commands, outbound image URLs or automatic provider edits.
"""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import logging
import time
from pathlib import Path

import discord
from aiohttp import web

import maintenance
import storage
from cards import safe

log = logging.getLogger("bambuddy-bot")
SETTINGS_FILE = Path.home() / ".config/bambuddy-discord-bot/notifications.json"
OUTBOX_FILE = Path(__file__).with_name("notification_outbox.json")
TITLES = {
    "notification": "📨 Powiadomienie Bambuddy",  # Native test/digest has no event field.
    "test": "🧪 Test powiadomień bota",
    "print_start": "🖨️ Rozpoczęto druk", "print_complete": "✅ Druk zakończony",
    "print_failed": "❌ Błąd wydruku", "print_stopped": "⏹️ Wydruk zatrzymany",
    "print_cancelled": "⏹️ Wydruk anulowany", "printer_online": "🟢 Drukarka online",
    "print_progress": "🖨️ Postęp wydruku", "printer_offline": "⚠️ Drukarka offline",
    "printer_error": "❌ Błąd drukarki", "filament_low": "⚠️ Niski poziom filamentu",
    "print_missing_spool_assignment": "⚠️ Brak przypisania szpuli",
    "billing_charge_failed": "⚠️ Nie zapisano rozliczenia wydruku",
    "maintenance_due": "🔧 Wymagana konserwacja", "ai_failure_detection": "⚠️ Wykryto możliwy błąd wydruku",
    "ams_humidity_high": "⚠️ Wysoka wilgotność AMS", "ams_temperature_high": "⚠️ Wysoka temperatura AMS",
    "ams_ht_humidity_high": "⚠️ Wysoka wilgotność AMS-HT", "ams_ht_temperature_high": "⚠️ Wysoka temperatura AMS-HT",
    "ams_drying_suspended": "⚠️ Suszenie AMS zawieszone",
    "ha_sensor_alert": "⚠️ Alarm czujnika", "location_ha_sensor_alert": "⚠️ Alarm czujnika magazynu",
    "plate_not_empty": "⚠️ Wykryto przedmiot na płycie", "plate_clear_required": "🧹 Opróżnij płytę",
    "bed_cooled": "🌡️ Płyta ostygła", "first_layer_complete": "✅ Pierwsza warstwa ukończona",
    "stock_reorder_alert": "⚠️ Uzupełnij zapas filamentu", "stock_break_alert": "⚠️ Ryzyko braku filamentu",
    "queue_job_added": "📥 Dodano zadanie do kolejki", "queue_job_assigned": "🖨️ Przydzielono drukarkę",
    "queue_job_started": "🖨️ Uruchomiono zadanie kolejki", "queue_job_waiting": "⏳ Zadanie czeka",
    "queue_job_skipped": "⏭️ Pominięto zadanie", "queue_job_failed": "❌ Nie uruchomiono zadania",
    "queue_completed": "✅ Kolejka zakończona",
}
FIELDS = {
    "photo_note": "Zdjęcie stołu", "print_log_id": "Wpis historii Bambuddy",
    "printer": "Drukarka", "filename": "Plik", "job_name": "Zadanie",
    "username": "Użytkownik Bambuddy", "estimated_time": "Szacowany czas",
    "eta": "Przewidywany koniec", "duration": "Czas druku", "progress": "Postęp",
    "remaining_time": "Pozostało", "reason": "Powód", "waiting_reason": "Powód oczekiwania",
    "error_type": "Rodzaj błędu", "error_detail": "Szczegóły błędu",
    "slot": "Slot", "remaining_percent": "Pozostały filament (%)", "ams_label": "AMS",
    "humidity": "Wilgotność", "temperature": "Temperatura", "threshold": "Próg",
    "filament_grams": "Filament (g)", "completed_count": "Zakończone zadania",
}


def read_settings():
    if not SETTINGS_FILE.exists():
        return None
    if SETTINGS_FILE.is_symlink() or SETTINGS_FILE.stat().st_mode & 0o077:
        raise ValueError("Receiver settings must be a private regular file")
    settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    if (not isinstance(settings.get("token"), str) or len(settings["token"]) < 32 or
            not isinstance(settings.get("channel_id"), int) or not settings.get("allowed_ips") or
            settings.get("host") in (None, "", "0.0.0.0", "::")):
        raise ValueError("Invalid receiver settings")
    return settings


def normalize(payload):
    if not isinstance(payload, dict) or payload.get("source") != "Bambuddy":
        raise ValueError("Invalid event source")
    event = payload.get("event", "notification")
    if event not in TITLES:
        # In particular never relay account/password-reset email events.
        raise ValueError("Unsupported event")
    if not isinstance(payload.get("timestamp"), str) or not payload["timestamp"]:
        raise ValueError("Missing event timestamp")
    result = {key: str(payload[key])[:4000] for key in
              ("event", "timestamp", "title", "message", *FIELDS) if payload.get(key) is not None}
    result["source"] = "Bambuddy"
    result["event"] = event
    raw_image = payload.get("image")
    if isinstance(raw_image, str) and len(raw_image) <= 4_000_000:
        try:
            image = base64.b64decode(raw_image, validate=True)
            if image.startswith(b"\xff\xd8\xff") or image.startswith(b"\x89PNG\r\n\x1a\n"):
                result["image"] = raw_image
        except ValueError:
            pass  # Keep the alert text even if its photo is malformed.
    return result


def event_id(payload):
    return hashlib.sha256(json.dumps({k:v for k,v in payload.items() if k != "image"},
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def event_embed(payload, key):
    event = payload["event"]
    color = 0xDA373C if "failed" in event or "error" in event else 0x5865F2
    if event == "print_complete":
        color = 0x248046
    embed = discord.Embed(title=TITLES[event], color=color,
        description=safe(payload.get("message") or payload.get("title") or "Zdarzenie z Bambuddy", 1800))
    for field, label in FIELDS.items():
        if field in payload and len(embed.fields) < 10:
            embed.add_field(name=label, value=safe(payload[field], 220) or "—", inline=field not in ("filename", "reason", "error_detail"))
    embed.set_footer(text=f"Bambuddy → bot Discord • zdarzenie {key[:20]}")
    if payload.get("image"):
        embed.set_image(url="attachment://snapshot." + ("jpg" if base64.b64decode(payload["image"]).startswith(b"\xff\xd8") else "png"))
    return embed


class Outbox:
    def __init__(self, path=OUTBOX_FILE):
        self.path = path
        self.data = storage.read(path)
        if any(x.get("state") not in ("pending", "sending", "sent") or not isinstance(x.get("payload"), dict)
               for x in self.data.values()):
            raise ValueError("Invalid notification outbox")
        self.lock = asyncio.Lock()

    def save(self, updated):
        storage.write(self.path, updated)
        self.data = updated

    async def accept(self, payload):
        key = event_id(payload)
        async with self.lock:
            if key in self.data:
                return key
            pending = [r for r in self.data.values() if r["state"] != "sent"]
            if len(pending) >= 100 or sum(len(json.dumps(r)) for r in pending) + len(json.dumps(payload)) > 32_000_000:
                raise OverflowError("Notification outbox full")
            now = time.time()
            updated = {k:v for k,v in self.data.items() if v["state"] != "sent" or now-v.get("sent_at", now) < 7*86400}
            updated[key] = dict(state="pending", payload=payload, received_at=now, attempts=0)
            self.save(updated)  # Acknowledge only after durable acceptance.
        return key

    async def update(self, key, **changes):
        async with self.lock:
            record = dict(self.data[key], **changes)
            self.save(dict(self.data, **{key:record}))


class NotificationRelay:
    def __init__(self, bot, settings, outbox):
        self.bot, self.settings, self.outbox = bot, settings, outbox
        self.runner = None
        self.worker = None

    def authorized(self, request):
        # Never trust forwarded headers for source-IP checks.
        token = request.headers.get("Authorization", "")
        return request.remote in self.settings["allowed_ips"] and hmac.compare_digest(token, "Bearer " + self.settings["token"])

    async def receive(self, request):
        if not self.authorized(request):
            raise web.HTTPForbidden()
        if maintenance.active():
            raise web.HTTPServiceUnavailable()
        try:
            payload = normalize(await request.json())
            key = await self.outbox.accept(payload)
        except (ValueError, TypeError):
            raise web.HTTPBadRequest() from None
        except (OSError, OverflowError):
            raise web.HTTPServiceUnavailable() from None
        return web.json_response({"accepted":key}, status=202)

    async def health(self, request):
        if not self.authorized(request):
            raise web.HTTPForbidden()
        return web.json_response({"ready":self.bot.is_ready(),
            "pending":sum(r["state"] != "sent" for r in self.outbox.data.values()),
            "sent":sum(r["state"] == "sent" for r in self.outbox.data.values()),
            "tests_sent":sum(r["state"] == "sent" and r["payload"].get("event") in ("test", "notification") for r in self.outbox.data.values())})

    async def deliver(self, key, record):
        channel = self.bot.get_channel(self.settings["channel_id"]) or await self.bot.fetch_channel(self.settings["channel_id"])
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            raise ValueError("Notification channel must accept text messages")
        # Reconcile an interrupted send by its stable footer before retrying.
        if record["state"] == "sending":
            marker = f"zdarzenie {key[:20]}"
            async for message in channel.history(limit=100):
                if message.author.id == self.bot.user.id and any(marker in (e.footer.text or "") for e in message.embeds):
                    await self.mark_sent(key, message.id)
                    return
        await self.outbox.update(key, state="sending", attempts=record.get("attempts", 0)+1)
        payload = record["payload"]
        options = dict(embed=self.build_embed(payload, key), allowed_mentions=self.allowed_mentions(payload, key))
        content = self.message_content(payload, key)
        if content:
            options["content"] = content
        photo = None
        if payload.get("image"):
            raw = base64.b64decode(payload["image"])
            photo = discord.File(io.BytesIO(raw), filename="snapshot." + ("jpg" if raw.startswith(b"\xff\xd8") else "png"))
            options["file"] = photo
            options['embed'].set_image(url='attachment://'+photo.filename)
        try:
            message = await channel.send(**options)
        finally:
            if photo:
                photo.close()
        await self.mark_sent(key, message.id)

    def build_embed(self, payload, key):
        return event_embed(payload, key)

    def message_content(self, payload, key):
        return None

    def allowed_mentions(self, payload, key):
        return discord.AllowedMentions.none()

    async def mark_sent(self, key, message_id):
        # Retain the small deduplication record, not large photos or rendered text.
        payload = {"event":self.outbox.data[key]["payload"]["event"]}
        await self.outbox.update(key, state="sent", message_id=message_id, sent_at=time.time(), payload=payload)

    async def pump(self):
        await self.bot.wait_until_ready()
        while True:
            if not maintenance.active():
                for key, record in list(self.outbox.data.items()):
                    if record["state"] == "sent" or maintenance.active():
                        continue
                    try:
                        await self.deliver(key, record)
                    except Exception as exc:
                        log.warning("Notification delivery deferred: %s", type(exc).__name__)
                        break
            await asyncio.sleep(10)

    async def start(self):
        app = web.Application(client_max_size=6_000_000)
        app.router.add_post("/bambuddy-events", self.receive)
        app.router.add_get("/health", self.health)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, self.settings["host"], self.settings["port"]).start()
        except BaseException:
            await self.runner.cleanup()
            raise
        self.worker = asyncio.create_task(self.pump())

    async def close(self):
        if self.worker:
            self.worker.cancel()
            try:
                await self.worker
            except asyncio.CancelledError:
                pass
        if self.runner:
            await self.runner.cleanup()

"""Relay tests: no listening sockets, Discord login, live data or real network."""
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import discord
from aiohttp import web
import notification_relay as nr
from cogs.commands import CommandsCog


def event(**changes):
    return dict(source="Bambuddy", event="print_start", timestamp="2026-08-28T12:30:00",
                title="Print", message="A print started", printer="Leosia", filename="part.3mf", **changes)


class FormatTests(unittest.TestCase):
    def test_missing_receiver_settings_disables_listener(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(nr,"SETTINGS_FILE",Path(tmp)/"absent.json"):
            self.assertIsNone(nr.read_settings())

    def test_settings_must_be_private_and_not_wildcard_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"settings.json"
            settings=dict(token="x"*40,channel_id=42,allowed_ips=["192.168.1.80"],host="192.168.1.85",port=18085)
            path.write_text(json.dumps(settings));path.chmod(0o600)
            with patch.object(nr,"SETTINGS_FILE",path):
                self.assertEqual(nr.read_settings()["host"], "192.168.1.85")
                path.chmod(0o644)
                with self.assertRaises(ValueError):nr.read_settings()
                path.chmod(0o600);settings["host"]="0.0.0.0";path.write_text(json.dumps(settings))
                with self.assertRaises(ValueError):nr.read_settings()

    def test_all_enabled_alarm_types_supported(self):
        for kind in ("print_start", "print_complete", "print_failed", "printer_error", "filament_low",
                     "billing_charge_failed", "ams_drying_suspended", "plate_not_empty", "queue_job_waiting",
                     "queue_job_skipped", "queue_job_failed"):
            payload=event();payload["event"]=kind
            self.assertEqual(nr.normalize(payload)["event"], kind)

    def test_native_test_without_event(self):
        payload=event();payload.pop("event")
        self.assertEqual(nr.normalize(payload)["event"], "notification")

    def test_sensitive_fields_and_urls_not_forwarded(self):
        payload=nr.normalize(event(password="secret", token="secret", finish_photo_url="http://private"))
        self.assertNotIn("password", payload)
        self.assertNotIn("token", payload)
        self.assertNotIn("finish_photo_url", payload)

    def test_private_account_events_rejected(self):
        for kind in ("user_created", "password_reset", "unknown"):
            payload=event();payload["event"]=kind
            with self.assertRaises(ValueError):nr.normalize(payload)

    def test_invalid_source_or_timestamp_rejected(self):
        for update in ({"source":"other"}, {"timestamp":None}, {"timestamp":""}):
            with self.assertRaises(ValueError):nr.normalize(event() | update)

    def test_image_validated_and_not_downloaded(self):
        png=base64.b64encode(b"\x89PNG\r\n\x1a\npicture").decode()
        self.assertEqual(nr.normalize(event(image=png))["image"], png)
        for value in ("invalid", base64.b64encode(b"<html>not image").decode()):
            self.assertNotIn("image", nr.normalize(event(image=value)))

    def test_bounded_embeds_and_mentions(self):
        payload=event() | {k:"@everyone **"+"x"*5000 for k in nr.FIELDS}
        payload["message"]="@everyone"+"x"*5000
        embed=nr.event_embed(nr.normalize(payload), "a"*64)
        self.assertLess(len(embed), 6000)
        self.assertNotIn("@everyone", str(embed.to_dict()))
        self.assertIn("zdarzenie "+"a"*20, embed.footer.text)


class OutboxTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"outbox.json"
        self.box=nr.Outbox(self.path)
        self.settings=dict(host="127.0.0.1", port=18085, token="x"*40, channel_id=42, allowed_ips=["192.168.1.80"])
        self.channel=Mock(spec=discord.TextChannel)
        self.channel.send=AsyncMock(return_value=NS(id=55))
        self.channel.history=Mock(return_value=self.history([]))
        self.bot=NS(get_channel=Mock(return_value=self.channel), fetch_channel=AsyncMock(), user=NS(id=100), is_ready=Mock(return_value=True))
        self.relay=nr.NotificationRelay(self.bot, self.settings, self.box)
        p=patch.object(nr.maintenance,"active",return_value=False);p.start();self.addCleanup(p.stop)

    @staticmethod
    async def history(messages):
        for message in messages:yield message

    def req(self, payload=None, *, ip="192.168.1.80", token=None):
        return NS(remote=ip, headers={"Authorization":token or "Bearer "+"x"*40}, json=AsyncMock(return_value=payload or event()))

    async def test_accept_durable_and_deduplicated_after_restart(self):
        key=await self.box.accept(nr.normalize(event()))
        restarted=nr.Outbox(self.path)
        self.assertEqual(await restarted.accept(nr.normalize(event())), key)
        self.assertEqual(len(restarted.data), 1)

    async def test_same_file_new_timestamp_is_new_event(self):
        await self.box.accept(nr.normalize(event()))
        await self.box.accept(nr.normalize(event() | {"timestamp":"2026-08-28T13:30:00"}))
        self.assertEqual(len(self.box.data), 2)

    async def test_failed_persistence_not_acknowledged(self):
        with patch.object(nr.storage,"write",side_effect=OSError()):
            with self.assertRaises(web.HTTPServiceUnavailable):await self.relay.receive(self.req())
        self.assertFalse(self.box.data)

    async def test_accept_returns_202_only_after_write(self):
        response=await self.relay.receive(self.req())
        self.assertEqual(response.status, 202)
        self.assertTrue(self.path.exists())

    async def test_wrong_ip_or_token_refused(self):
        for request in (self.req(ip="192.168.1.90"), self.req(token="Bearer wrong")):
            with self.assertRaises(web.HTTPForbidden):await self.relay.receive(request)
            request.json.assert_not_awaited()

    async def test_maintenance_refuses_acceptance(self):
        with patch.object(nr.maintenance,"active",return_value=True):
            with self.assertRaises(web.HTTPServiceUnavailable):await self.relay.receive(self.req())
        self.assertFalse(self.box.data)

    async def test_success_marks_sent_and_drops_photo(self):
        key=await self.box.accept(nr.normalize(event()))
        await self.relay.deliver(key, self.box.data[key])
        self.assertEqual(self.box.data[key]["state"], "sent")
        self.assertEqual(self.box.data[key]["payload"], {"event":"print_start"})
        self.assertEqual(self.channel.send.await_args.kwargs["allowed_mentions"].to_dict()["parse"], [])
        self.assertNotIn("content", self.channel.send.await_args.kwargs)

    async def test_delivery_uses_only_explicit_content_and_mentions_policy(self):
        key=await self.box.accept(nr.normalize(event()))
        self.relay.message_content=lambda payload,event_key:"<@123>"
        self.relay.allowed_mentions=lambda payload,event_key:discord.AllowedMentions(
            everyone=False,roles=False,users=[discord.Object(id=123)],replied_user=False)
        await self.relay.deliver(key,self.box.data[key])
        options=self.channel.send.await_args.kwargs
        self.assertEqual(options["content"],"<@123>")
        policy=options["allowed_mentions"].to_dict()
        self.assertEqual(policy.get("users"),[123])
        self.assertNotIn("roles",policy)
        self.assertNotIn("everyone",policy.get("parse",[]))

    async def test_failed_send_remains_durable_for_retry(self):
        key=await self.box.accept(nr.normalize(event()))
        self.channel.send.side_effect=OSError()
        with self.assertRaises(OSError):await self.relay.deliver(key, self.box.data[key])
        self.assertEqual(nr.Outbox(self.path).data[key]["state"], "sending")

    async def test_interrupted_send_reconciles_existing_message(self):
        key=await self.box.accept(nr.normalize(event()))
        await self.box.update(key,state="sending")
        message=NS(id=66,author=NS(id=100),embeds=[nr.event_embed(nr.normalize(event()), key)])
        self.channel.history.return_value=self.history([message])
        await self.relay.deliver(key,self.box.data[key])
        self.channel.send.assert_not_awaited()
        self.assertEqual(self.box.data[key]["message_id"],66)

    async def test_corrupt_json_rejected(self):
        self.path.write_text('{"broken":{}}')
        with self.assertRaises(ValueError):nr.Outbox(self.path)

    async def test_delivery_does_not_mark_sent_if_persist_fails(self):
        key=await self.box.accept(nr.normalize(event()))
        original=nr.storage.write
        def write(path, data):
            if data[key]["state"]=="sent":raise OSError()
            original(path,data)
        with patch.object(nr.storage,"write",side_effect=write):
            with self.assertRaises(OSError):await self.relay.deliver(key,self.box.data[key])
        self.assertEqual(nr.Outbox(self.path).data[key]["state"],"sending")


class QueueAuthorTests(unittest.IsolatedAsyncioTestCase):
    async def test_external_queue_has_system_nick_and_current_user(self):
        api=NS(get_queue=AsyncMock(return_value=[dict(id=9,library_file_name="part.3mf",created_by_username="@everyone")]),
               get_printer_status=AsyncMock(return_value=dict(state="RUNNING",current_print="part",remaining_time=10)),
               get_current_print_user=AsyncMock(return_value=dict(username="operator")))
        cog=CommandsCog(NS(bambuddy=api,printers=NS(resolve=AsyncMock(return_value=dict(id=3,name="Leosia")))))
        ctx=NS(interaction=None,send=AsyncMock())
        with patch.object(CommandsCog.show_queue.callback.__globals__["job_registry"],"get_for_queue_item",return_value=None), \
             patch.object(CommandsCog.show_queue.callback.__globals__["user_mapping"],"discord_id",return_value=None):
            await CommandsCog.show_queue.callback(cog,ctx,"3")
        text=ctx.send.await_args.kwargs["embed"].description
        self.assertIn("spoza bota · Bambuddy:",text)
        self.assertIn("**Użytkownik:** operator",text)
        self.assertNotIn("@everyone",text)

    async def test_external_queue_uses_mapping_without_losing_bambuddy_login(self):
        api=NS(get_queue=AsyncMock(return_value=[dict(id=9,library_file_name="part.3mf",created_by_username="alice")]),
               get_printer_status=AsyncMock(return_value=dict(state="RUNNING",current_print="part",remaining_time=10)),
               get_current_print_user=AsyncMock(return_value=dict(username="alice")))
        cog=CommandsCog(NS(bambuddy=api,printers=NS(resolve=AsyncMock(return_value=dict(id=3,name="Leosia")))))
        ctx=NS(interaction=None,send=AsyncMock())
        with patch.object(CommandsCog.show_queue.callback.__globals__["job_registry"],"get_for_queue_item",return_value=None), \
             patch.object(CommandsCog.show_queue.callback.__globals__["user_mapping"],"discord_id",return_value=123):
            await CommandsCog.show_queue.callback(cog,ctx,"3")
        text=ctx.send.await_args.kwargs["embed"].description
        self.assertGreaterEqual(text.count("<@123>"),2)
        self.assertIn("Bambuddy: alice",text)


if __name__ == "__main__":unittest.main()

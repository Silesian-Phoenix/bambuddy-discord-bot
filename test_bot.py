"""Offline regression tests: no Discord login, printer commands or real user data."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import discord
import aiohttp
import storage
import config
import approval_registry as ar
import job_registry as jr
import print_job
import user_keys
from cards import job_card
from permissions import can_approve, can_clear_plate
from cogs.approvals import ApprovalsCog, ApprovalView
from cogs.monitor import MonitorCog, display_state
from cogs.commands import ConfirmAction


def request(mid=123):
    return dict(message_id=mid, thread_id=10, guild_id=20, user_id=30,
        filename="part.v2.gcode.3mf", attachment_url="https://invalid.example/file",
        size_bytes=1024, folder_name="test", state="pending")


def client():
    return NS(get_printers=AsyncMock(return_value=[dict(id=1,name="Wersow",model="A1")]),get_queue=AsyncMock(return_value=[]),
        upload_file=AsyncMock(return_value={"id": 7}),
        get_or_create_folder=AsyncMock(return_value="8"),
        get_ams_filaments=AsyncMock(return_value=[dict(slot_idx=0, type="PLA", color="FFFFFF")]),
        get_file_filaments=AsyncMock(return_value=[dict(index=0, type="PLA", color="FFFFFF")]),
        add_to_queue=AsyncMock(return_value=dict(id=9, printer_id="1", library_file_id=7, status="pending")))


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patches = [patch.object(ar,"APPROVALS_FILE",Path(self.tmp.name)/"approvals.json"),
            patch.object(jr,"JOBS_FILE",Path(self.tmp.name)/"jobs.json"),patch.object(config,"PRINTER_ID","1")]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)
        ar.load(); jr.load()

    def test_legacy_load_without_mutation(self):
        legacy={"7":{"filename":"old.gcode.3mf","user_id":30,"notified_finish":False}}
        jr.JOBS_FILE.write_text(json.dumps(legacy),encoding="utf-8")
        jr.load()
        self.assertEqual(jr.all_jobs(),legacy)

    def test_atomic_write_preserves_old_on_replace_error(self):
        ar.put(1, request())
        previous=ar.APPROVALS_FILE.read_bytes()
        with patch("storage.os.replace",side_effect=OSError("disk")):
            with self.assertRaises(OSError): ar.put(2, request(2))
        self.assertEqual(ar.APPROVALS_FILE.read_bytes(),previous)
        self.assertIsNone(ar.get(2))

    def test_corrupt_registry_fails_closed(self):
        jr.JOBS_FILE.write_text("[1]",encoding="utf-8")
        with self.assertRaises(ValueError): jr.load()

    def test_returned_records_are_copies(self):
        ar.put(1, request())
        ar.get(1)["state"]="oops"
        self.assertEqual(ar.get(1)["state"],"pending")

    def test_reprints_keep_distinct_queue_ids(self):
        jr.put(1,dict(file_id="7",queue_id="10",user_id=1))
        jr.put(2,dict(file_id="7",queue_id="11",user_id=2))
        self.assertEqual(jr.get_for_queue_item(dict(id=10,library_file_id=7))["user_id"],1)
        self.assertEqual(jr.get_for_queue_item(dict(id=11,library_file_id=7))["user_id"],2)

    def test_legacy_ambiguity_does_not_bind(self):
        jr.put("7",dict(filename="same.gcode.3mf",notified_finish=False))
        items=[dict(id=10,library_file_id=7,printer_id=1,status="pending"),dict(id=11,library_file_id=7,printer_id=1,status="printing")]
        self.assertNotIn("queue_id",jr.bind_legacy("7",items))

    def test_legacy_unique_active_id_binds(self):
        jr.put("7",dict(notified_finish=False))
        job=jr.bind_legacy("7",[dict(id=10,library_file_id=7,printer_id=1,status="printing")])
        self.assertEqual(job["queue_id"],"10")


class StateTests(unittest.TestCase):
    def test_only_queue_completed_means_success(self):
        for state in ("PAUSE","PAUSED","FINISH","IDLE","OFFLINE","FAILED","unknown"):
            with self.subTest(state=state):
                self.assertNotEqual(display_state({"status":"printing"},{"state":state}),"completed")

    def test_terminal_queue_authoritative_without_printer(self):
        for state in ("completed","failed","cancelled","skipped"):
            self.assertEqual(display_state({"status":state},None),state)

    def test_pause_and_offline(self):
        self.assertEqual(display_state({"status":"printing"},{"state":"PAUSE"}),"paused")
        self.assertEqual(display_state({"status":"printing"},None),"offline")
        self.assertEqual(display_state({"status":"printing"},{"state":"RUNNING","connected":False}),"offline")

    def test_pending_not_attached_to_current_print(self):
        self.assertEqual(display_state({"status":"pending"},{"state":"RUNNING"}),"queued")

    def test_cards_bound_untrusted_text_and_show_zero(self):
        r=request(); r.update(filename="@everyone"+"x"*2000,ams_text="x"*5000)
        embed=job_card(r,"printing",detail="x"*5000,telemetry={"progress":0,"remaining_time":0})
        self.assertLess(len(embed),6000)
        self.assertLessEqual(len(embed.description),4096)
        self.assertTrue(all(len(f.value)<=1024 for f in embed.fields))
        self.assertIn("0%",str(embed.to_dict()))
        self.assertNotIn("http://",str(embed.to_dict()))

    def test_approval_roles_can_clear_plate(self):
        with patch.multiple(config,APPROVER_ROLE_IDS=[5],APPROVER_ID=6,SUPERUSER_IDS={7}):
            member=NS(id=8,roles=[NS(id=5)],bot=False)
            self.assertTrue(can_approve(member));self.assertTrue(can_clear_plate(member))
            self.assertTrue(can_clear_plate(NS(id=7,roles=[],bot=False)))
            self.assertFalse(can_approve(NS(id=6,roles=[],bot=False)))
            self.assertTrue(can_clear_plate(NS(id=6,roles=[],bot=False)))
            self.assertFalse(can_clear_plate(NS(id=9,roles=[NS(id=1)],bot=False)))
            self.assertFalse(can_clear_plate(NS(id=8,roles=[NS(id=5)],bot=True)))


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        network=patch("aiohttp.ClientSession._request",side_effect=AssertionError("Unexpected network in offline test"))
        network.start();self.addCleanup(network.stop)
        for p in [patch.object(ar,"APPROVALS_FILE",Path(self.tmp.name)/"a.json"),
                  patch.object(jr,"JOBS_FILE",Path(self.tmp.name)/"j.json"),patch.object(config,"PRINTER_ID","1"),
                  patch.object(user_keys,"KEYS_FILE",Path(self.tmp.name)/"k.json")]:
            p.start();self.addCleanup(p.stop)
        ar.load();jr.load()
        self.r=request();ar.put(123,self.r)
        self.message=NS(id=123,edit=AsyncMock(),jump_url="https://discord.com/channels/20/10/123")
        self.thread=NS(fetch_message=AsyncMock(return_value=self.message),send=AsyncMock())
        self.client=client()
        download=patch("print_job.download_url",new_callable=AsyncMock)
        self.download=download.start();self.addCleanup(download.stop)

    async def run_job(self, confirm=False):
        return await print_job.run(self.client,ar.get(123),self.thread,self.message,confirm)

    async def test_success_records_queue_identity_and_removes_request(self):
        self.assertEqual(await self.run_job(),"queued")
        self.assertIsNone(ar.get(123));self.assertEqual(jr.get(123)["queue_id"],"9")
        self.assertNotIn("attachment_url",jr.get(123))
        self.client.add_to_queue.assert_awaited_once()

    async def test_registered_author_key_uploads_and_queues(self):
        author=client()
        with patch("user_keys.client_for",return_value=(author,"mnowak")) as chooser:
            self.assertEqual(await self.run_job(),"queued")
        chooser.assert_called_with(30,self.client)
        author.upload_file.assert_awaited_once();author.add_to_queue.assert_awaited_once()
        self.client.upload_file.assert_not_awaited();self.client.add_to_queue.assert_not_awaited()
        self.client.get_or_create_folder.assert_awaited_once()

    async def test_upload_goes_to_author_folder(self):
        with patch("user_mapping.username_for",return_value="mnowak"):
            self.assertEqual(await self.run_job(),"queued")
        self.client.get_or_create_folder.assert_awaited_once_with("mnowak")
        self.assertEqual(jr.get(123)["folder_name"],"mnowak")

    async def test_key_owner_login_wins_and_unmapped_uses_shared_folder(self):
        author=client()
        with patch("user_keys.client_for",return_value=(author,"kmichalik")),patch("user_mapping.username_for",return_value=None):
            self.assertEqual(await self.run_job(),"queued")
        self.client.get_or_create_folder.assert_awaited_once_with("kmichalik")

    async def test_unmapped_author_uses_shared_discord_folder(self):
        with patch("user_mapping.username_for",return_value=None):
            self.assertEqual(await self.run_job(),"queued")
        self.client.get_or_create_folder.assert_awaited_once_with(config.UPLOAD_FOLDER_NAME)

    async def test_without_author_key_service_client_is_used(self):
        self.assertEqual(await self.run_job(),"queued")
        self.client.upload_file.assert_awaited_once();self.client.add_to_queue.assert_awaited_once()

    async def test_failed_upload_preserves_request_without_job(self):
        self.client.upload_file.side_effect=OSError("network")
        self.assertEqual(await self.run_job(),"retry")
        self.assertIsNotNone(ar.get(123));self.assertIsNone(jr.get(123))
        self.client.add_to_queue.assert_not_awaited()

    async def test_unknown_ams_never_queues(self):
        self.client.get_ams_filaments.side_effect=TimeoutError()
        self.assertEqual(await self.run_job(),"retry")
        self.client.add_to_queue.assert_not_awaited()

    async def test_missing_material_never_queues(self):
        self.client.get_file_filaments.return_value=[dict(index=0,type="PETG",color="FFFFFF")]
        self.assertEqual(await self.run_job(),"retry")
        self.client.add_to_queue.assert_not_awaited()

    async def test_color_substitution_requires_second_confirmation(self):
        self.client.get_ams_filaments.return_value[0]["color"]="000000"
        self.assertEqual(await self.run_job(),"needs_filament_confirmation")
        self.client.add_to_queue.assert_not_awaited()
        self.assertEqual(await self.run_job(confirm=True),"queued")
        self.client.upload_file.assert_awaited_once()

    async def test_ams_changed_since_confirmation_requires_another_decision(self):
        self.client.get_ams_filaments.return_value[0]["color"]="000000"
        await self.run_job()
        self.client.get_ams_filaments.return_value[0]["color"]="FF0000"
        self.assertEqual(await self.run_job(confirm=True),"needs_filament_confirmation")
        self.client.add_to_queue.assert_not_awaited()

    async def test_timeout_does_not_repost(self):
        self.client.add_to_queue.side_effect=TimeoutError()
        self.assertEqual(await self.run_job(),"uncertain")
        self.assertEqual(await self.run_job(),"uncertain")
        self.client.add_to_queue.assert_awaited_once()

    async def test_reconcile_lost_response_without_repost(self):
        self.client.add_to_queue.side_effect=TimeoutError()
        await self.run_job()
        self.client.get_queue.return_value=[dict(id=55,printer_id=1,library_file_id=7,status="printing")]
        self.assertEqual(await self.run_job(),"queued")
        self.assertEqual(jr.get(123)["queue_id"],"55")
        self.client.add_to_queue.assert_awaited_once()

    async def test_old_queue_item_not_misidentified_as_new(self):
        self.client.get_queue.return_value=[dict(id=55,printer_id=1,library_file_id=7,status="completed")]
        self.client.add_to_queue.side_effect=TimeoutError()
        await self.run_job()
        self.assertEqual(await self.run_job(),"uncertain")

    async def test_validation_rejection_can_retry(self):
        self.client.add_to_queue.side_effect=aiohttp.ClientResponseError(None,(),status=422)
        self.assertEqual(await self.run_job(),"retry")

    async def test_restart_preserves_ambiguous_state(self):
        r=ar.get(123);r.update(state="queue_submitting",file_id="7",queue_baseline=[]);ar.put(123,r);ar.load()
        self.assertEqual(await self.run_job(),"uncertain")
        self.client.add_to_queue.assert_not_awaited()

    async def test_existing_committed_job_recovered(self):
        r=ar.get(123);r["state"]="uncertain";ar.put(123,r)
        jr.put(123,dict(r,queue_id="9",state="queued"))
        self.assertEqual(await self.run_job(),"queued")
        self.client.add_to_queue.assert_not_awaited()

    async def test_attachment_refetched_from_source(self):
        r=ar.get(123);r.update(source_message_id=44,attachment_id=45);ar.put(123,r)
        self.thread.fetch_message.return_value=NS(attachments=[NS(id=45,url="https://invalid.example/fresh")])
        await self.run_job()
        self.assertEqual(self.download.await_args.args[0],"https://invalid.example/fresh")

    async def test_double_approval_only_submits_once(self):
        member=NS(id=31,roles=[NS(id=5)],bot=False)
        guild=NS(id=20,fetch_member=AsyncMock(return_value=member))
        bot=NS(bambuddy=self.client,get_channel=Mock(return_value=self.thread))
        cog=ApprovalsCog(bot)
        with patch.multiple(config,APPROVER_ROLE_IDS=[5],SUPERUSER_IDS=set()):
            results=await asyncio.gather(cog.decide(123,10,guild,31,True),cog.decide(123,10,guild,31,True))
        self.client.add_to_queue.assert_awaited_once()
        self.assertIn("To zgłoszenie zostało już obsłużone.",results)

    async def test_unauthorized_approval_does_not_mutate(self):
        guild=NS(id=20,fetch_member=AsyncMock(return_value=NS(id=31,roles=[],bot=False)))
        cog=ApprovalsCog(NS(bambuddy=self.client))
        with patch.multiple(config,APPROVER_ROLE_IDS=[5],SUPERUSER_IDS=set()):
            result=await cog.decide(123,10,guild,31,True)
        self.assertIn("Nie masz",result);self.assertEqual(ar.get(123)["state"],"pending")

    async def test_buttons_are_persistent(self):
        view=ApprovalView(NS())
        self.assertTrue(view.is_persistent())
        uncertain=ApprovalView(NS(),"uncertain")
        self.assertTrue(uncertain.reject.disabled)

    async def test_maintenance_denies_submission_without_mutation(self):
        cog=ApprovalsCog(NS())
        with patch("maintenance.active",return_value=True):
            result=await cog.decide(123,10,None,31,True)
        self.assertIn("aktualizacja",result)
        self.assertEqual(ar.get(123)["state"],"pending")

    async def test_queue_identity_mismatch_keeps_request_uncertain(self):
        self.client.add_to_queue.return_value=dict(id=9,printer_id=999,library_file_id=7)
        self.assertEqual(await self.run_job(),"uncertain")
        self.assertIsNone(jr.get(123))

    async def test_rejection_cannot_cancel_uncertain_submission(self):
        r=ar.get(123);r["state"]="uncertain";ar.put(123,r)
        member=NS(id=31,roles=[NS(id=5)],bot=False)
        guild=NS(id=20,fetch_member=AsyncMock(return_value=member))
        cog=ApprovalsCog(NS(get_channel=Mock(return_value=self.thread)))
        with patch.multiple(config,APPROVER_ROLE_IDS=[5],SUPERUSER_IDS=set()):
            result=await cog.decide(123,10,guild,31,False,"test")
        self.assertIn("Najpierw",result)
        self.assertEqual(ar.get(123)["state"],"uncertain")

    async def test_monitor_failed_send_retries_without_marking_finish(self):
        monitor=MonitorCog.__new__(MonitorCog)
        monitor.bot=NS(get_channel=Mock(return_value=self.thread))
        monitor._last_edit={};monitor._last_state={};monitor._signatures={}
        job=dict(request(),state="completed",queue_id="9",notified_finish=False)
        jr.put(123,job)
        self.thread.send.side_effect=OSError("Discord offline")
        with self.assertRaises(OSError): await monitor.publish("123",job,None)
        self.assertFalse(jr.get(123)["notified_finish"])
        self.thread.send.side_effect=None
        await monitor.publish("123",jr.get(123),None)
        self.assertTrue(jr.get(123)["notified_finish"])

    async def test_monitor_pause_does_not_send_terminal_ping(self):
        monitor=MonitorCog.__new__(MonitorCog)
        monitor.bot=NS(get_channel=Mock(return_value=self.thread))
        monitor._last_edit={};monitor._last_state={};monitor._signatures={}
        job=dict(request(),state="paused",queue_id="9",notified_finish=False)
        await monitor.publish("123",job,{"progress":42})
        self.thread.send.assert_not_awaited()
        self.assertFalse(jr.get(123)["notified_finish"])

    async def test_cancel_does_not_stop_started_print(self):
        api=NS(get_queue_item=AsyncMock(return_value=dict(id=9,status="printing",printer_id="1")),cancel_queue_item=AsyncMock())
        view=ConfirmAction(NS(bambuddy=api),31,20,"cancel","9",printer_id="1")
        member=NS(id=31,roles=[NS(id=5)],bot=False)
        interaction=NS(user=member,guild_id=20,guild=NS(fetch_member=AsyncMock(return_value=member)),
            response=NS(defer=AsyncMock()),followup=NS(send=AsyncMock()))
        with patch.multiple(config,APPROVER_ROLE_IDS=[5],SUPERUSER_IDS=set()):
            await view.confirm.callback(interaction)
        api.cancel_queue_item.assert_not_awaited()

    async def test_plate_rechecks_state_before_command(self):
        api=NS(get_printer_status=AsyncMock(return_value={"state":"RUNNING"}),clear_plate=AsyncMock())
        view=ConfirmAction(NS(bambuddy=api),31,20,"plate",printer_id="1")
        member=NS(id=31)
        interaction=NS(user=member,guild_id=20,guild=NS(fetch_member=AsyncMock(return_value=member)),
            response=NS(defer=AsyncMock()),followup=NS(send=AsyncMock()))
        with patch.object(config,"SUPERUSER_IDS",{31}):
            await view.confirm.callback(interaction)
        api.clear_plate.assert_not_awaited()

    async def test_plate_allowed_after_failed_print(self):
        api=NS(get_printer_status=AsyncMock(return_value={"state":"FAILED","connected":True}),clear_plate=AsyncMock())
        view=ConfirmAction(NS(bambuddy=api),31,20,"plate",printer_id="2")
        member=NS(id=31)
        interaction=NS(user=member,guild_id=20,guild=NS(fetch_member=AsyncMock(return_value=member)),
            response=NS(defer=AsyncMock()),followup=NS(send=AsyncMock()),edit_original_response=AsyncMock())
        with patch.object(config,"SUPERUSER_IDS",{31}):
            await view.confirm.callback(interaction)
        api.clear_plate.assert_awaited_once_with("2")


if __name__ == "__main__":
    unittest.main()

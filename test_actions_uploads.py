"""Ephemeral confirmation regression and shared upload inbox; all calls mocked."""
import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord
import aiohttp
import approval_registry as ar
import job_registry as jr
from bambuddy_client import BambuddyClient
from cogs.commands import ConfirmAction
from test_bot import PipelineTests


def not_found():
    return discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Message")


class ConfirmationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = NS(get_queue_item=AsyncMock(return_value=dict(id=123, status="pending", printer_id=3)),
                      cancel_queue_item=AsyncMock(), clear_plate=AsyncMock(),
                      get_printer_status=AsyncMock(return_value=dict(connected=True, state="FINISH")))
        self.member = NS(id=31)
        self.interaction = NS(user=self.member, guild_id=20,
            guild=NS(fetch_member=AsyncMock(return_value=self.member)),
            response=NS(defer=AsyncMock(), send_message=AsyncMock()),
            followup=NS(send=AsyncMock()), edit_original_response=AsyncMock(),
            message=NS(edit=AsyncMock(side_effect=not_found())))
        globals_ = ConfirmAction.confirm.__globals__
        for p in (patch.dict(globals_, can_approve=lambda m: True, can_clear_plate=lambda m: True),
                  patch.object(globals_["maintenance"], "active", return_value=False),
                  patch.object(globals_["job_registry"], "get_for_queue_item", return_value=None)):
            p.start(); self.addCleanup(p.stop)
        self.view = ConfirmAction(NS(bambuddy=self.api), 31, 20, "cancel", "123", printer_id="3")
        self.addCleanup(self.view.stop)

    async def test_ephemeral_confirmation_uses_interaction_route(self):
        await self.view.confirm.callback(self.interaction)
        self.api.cancel_queue_item.assert_awaited_once_with("123")
        self.interaction.response.defer.assert_awaited_once_with(thinking=False)
        self.interaction.message.edit.assert_not_awaited()
        self.interaction.edit_original_response.assert_awaited_once()
        self.assertIn("Wysłano anulowanie", self.interaction.followup.send.await_args.args[0])
        self.assertTrue(all(c.disabled for c in self.view.children))

    async def test_discord_edit_failure_does_not_report_api_failure(self):
        self.interaction.edit_original_response.side_effect = not_found()
        await self.view.confirm.callback(self.interaction)
        self.assertIn("Wysłano anulowanie", self.interaction.followup.send.await_args.args[0])
        self.assertNotIn("Nie potwierdzono", self.interaction.followup.send.await_args.args[0])
        await self.view.confirm.callback(self.interaction)
        self.api.cancel_queue_item.assert_awaited_once()

    async def test_both_discord_replies_fail_without_repeating_action(self):
        self.interaction.edit_original_response.side_effect = not_found()
        self.interaction.followup.send.side_effect = not_found()
        await self.view.confirm.callback(self.interaction)
        self.api.cancel_queue_item.assert_awaited_once()
        self.assertTrue(self.view.used)

    async def test_uncertain_api_is_never_repeated(self):
        self.api.cancel_queue_item.side_effect = TimeoutError()
        await self.view.confirm.callback(self.interaction)
        self.assertIn("Nie potwierdzono", self.interaction.followup.send.await_args.args[0])
        self.interaction.edit_original_response.assert_not_awaited()
        await self.view.confirm.callback(self.interaction)
        self.api.cancel_queue_item.assert_awaited_once()

    async def test_changed_printer_status_or_identity_refused(self):
        for change in ({"id":124}, {"printer_id":4}, {"status":"printing"}, {"status":"cancelled"}):
            self.api.get_queue_item.return_value = dict(id=123, status="pending", printer_id=3) | change
            await self.view.confirm.callback(self.interaction)
        self.api.cancel_queue_item.assert_not_awaited()

    async def test_other_user_refused(self):
        self.interaction.user = NS(id=99)
        await self.view.confirm.callback(self.interaction)
        self.api.get_queue_item.assert_not_awaited()
        self.api.cancel_queue_item.assert_not_awaited()

    async def test_member_without_ownership_or_role_refused(self):
        with patch.dict(ConfirmAction.confirm.__globals__, can_approve=lambda m: False):
            await self.view.confirm.callback(self.interaction)
        self.api.cancel_queue_item.assert_not_awaited()

    async def test_plate_uses_same_safe_confirmation(self):
        view = ConfirmAction(NS(bambuddy=self.api), 31, 20, "plate", printer_id="3")
        self.addCleanup(view.stop)
        await view.confirm.callback(self.interaction)
        self.api.clear_plate.assert_awaited_once_with("3")
        self.interaction.edit_original_response.assert_awaited_once()
        self.interaction.message.edit.assert_not_awaited()

    async def test_simultaneous_clicks_only_cancel_once(self):
        await asyncio.gather(self.view.confirm.callback(self.interaction), self.view.confirm.callback(self.interaction))
        self.api.cancel_queue_item.assert_awaited_once()

    async def test_plate_permission_denied_has_actionable_message_and_no_retry(self):
        self.api.clear_plate.side_effect = aiohttp.ClientResponseError(None, (), status=403, message='secret')
        view = ConfirmAction(NS(bambuddy=self.api),31,20,'plate',printer_id='3')
        self.addCleanup(view.stop)
        await view.confirm.callback(self.interaction)
        text = self.interaction.followup.send.await_args.args[0]
        self.assertIn('HTTP 403', text)
        self.assertIn('can_control_printer', text)
        self.assertNotIn('secret', text)
        self.assertNotIn('Potwierdzono opróżnienie', text)
        await view.confirm.callback(self.interaction)
        self.api.clear_plate.assert_awaited_once()

    async def test_expired_key_and_server_error_are_not_success(self):
        for status in (401,500):
            self.view.used=False
            self.api.cancel_queue_item.side_effect = aiohttp.ClientResponseError(None, (), status=status, message='secret')
            await self.view.confirm.callback(self.interaction)
            text = self.interaction.followup.send.await_args.args[0]
            self.assertIn(f'HTTP {status}',text)
            self.assertNotIn('secret',text)
            if status==500:self.assertIn('Nie potwierdzono',text)

    async def test_running_plate_never_cleared(self):
        self.api.get_printer_status.return_value=dict(connected=True,state='RUNNING')
        view = ConfirmAction(NS(bambuddy=self.api),31,20,'plate',printer_id='3')
        self.addCleanup(view.stop)
        await view.confirm.callback(self.interaction)
        self.api.clear_plate.assert_not_awaited()


class FolderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = BambuddyClient("https://invalid.example", "synthetic-key")
        self.api.list_folders = AsyncMock(return_value=[])
        self.api.create_folder = AsyncMock(return_value=dict(id=25, name="Discord", parent_id=None))

    async def test_reuses_existing_root_case_insensitively(self):
        self.api.list_folders.return_value = [dict(id=25, name="DISCORD", parent_id=None)]
        self.assertEqual(await self.api.get_or_create_folder("Discord"), "25")
        self.api.create_folder.assert_not_awaited()

    async def test_nested_same_name_not_used(self):
        self.api.list_folders.return_value = [dict(id=9, name="Discord", parent_id=7)]
        self.assertEqual(await self.api.get_or_create_folder("Discord"), "25")
        self.api.create_folder.assert_awaited_once_with("Discord")

    async def test_ambiguous_root_refused(self):
        self.api.list_folders.return_value = [dict(id=i, name="Discord", parent_id=None) for i in (1, 2)]
        with self.assertRaises(ValueError):
            await self.api.get_or_create_folder("Discord")
        self.api.create_folder.assert_not_awaited()

    async def test_no_folder_create_after_failed_listing(self):
        self.api.list_folders.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.api.get_or_create_folder("Discord")
        self.api.create_folder.assert_not_awaited()

    async def test_missing_id_never_uploads_to_none(self):
        self.api.create_folder.return_value = {}
        with self.assertRaises(ValueError):
            await self.api.get_or_create_folder("Discord")

    async def test_concurrent_creation_only_once(self):
        folders = []
        async def listing():
            await asyncio.sleep(0)
            return list(folders)
        async def create(name):
            await asyncio.sleep(0)
            item = dict(id=25, name=name, parent_id=None)
            folders.append(item)
            return item
        self.api.list_folders.side_effect = listing
        self.api.create_folder.side_effect = create
        ids = await asyncio.gather(*(self.api.get_or_create_folder("Discord") for _ in range(3)))
        self.assertEqual(ids, ["25"]*3)
        self.api.create_folder.assert_awaited_once()


class UploadTests(PipelineTests):
    async def test_old_thread_folder_overridden_for_new_upload(self):
        self.assertEqual(await self.run_job(), "queued")
        self.client.get_or_create_folder.assert_awaited_once_with("Discord")
        self.assertEqual(self.client.upload_file.await_args.kwargs["folder_id"], "8")
        self.assertEqual(jr.get(123)["folder_name"], "Discord")

    async def test_existing_upload_not_moved_or_uploaded_again(self):
        self.r.update(file_id="7", folder_name="Old thread")
        ar.put(123, self.r)
        self.assertEqual(await self.run_job(), "queued")
        self.client.get_or_create_folder.assert_not_awaited()
        self.client.upload_file.assert_not_awaited()
        self.assertEqual(jr.get(123)["folder_name"], "Old thread")

    async def test_folder_failure_does_not_upload_to_root(self):
        self.client.get_or_create_folder.side_effect = ValueError("ambiguous folder")
        self.assertEqual(await self.run_job(), "retry")
        self.client.upload_file.assert_not_awaited()
        self.client.add_to_queue.assert_not_awaited()


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for cls in (ConfirmationTests, FolderTests):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    for name in UploadTests.__dict__:
        if name.startswith("test_"):
            suite.addTest(UploadTests(name))
    return suite


if __name__ == "__main__":
    unittest.main()

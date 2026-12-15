"""User mapping tests; no Discord, API or production files are touched."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from unittest.mock import patch

import user_mapping as mapping
from cogs.printer_notifications import PrinterNotificationsCog


class UserMappingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "user_mappings.json"
        self.patch = patch.object(mapping, "MAPPINGS_FILE", self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        mapping._mappings = {}
        mapping._stamp = None
        mapping._bad_stamp = None

    def test_command_write_is_simple_json_and_case_insensitive(self):
        mapping.put("  Alice ", 123456789)
        self.assertEqual(json.loads(self.path.read_text()), {"alice": "123456789"})
        self.assertEqual(mapping.discord_id("ALICE"), 123456789)

    def test_username_for_is_reverse_lookup(self):
        mapping.put("mnowak", 30)
        mapping.put("kmichalik", 31)
        self.assertEqual(mapping.username_for(30), "mnowak")
        self.assertEqual(mapping.username_for("31"), "kmichalik")
        self.assertIsNone(mapping.username_for(99))
        self.assertIsNone(mapping.username_for(None))
        mapping.put("drugie", 30)  # niejednoznaczne: dwa konta na jedną osobę
        self.assertIsNone(mapping.username_for(30))

    def test_manual_file_change_is_reloaded_without_restart(self):
        self.path.write_text('{"alice":"111"}', encoding="utf-8")
        self.assertEqual(mapping.discord_id("alice"), 111)
        self.path.write_text('{"alice":"222", "bob":"333"}\n', encoding="utf-8")
        self.assertEqual(mapping.discord_id("alice"), 222)
        self.assertEqual(mapping.discord_id("BOB"), 333)

    def test_invalid_manual_json_keeps_last_valid_mapping_for_delivery(self):
        self.path.write_text('{"alice":"111"}', encoding="utf-8")
        self.assertEqual(mapping.discord_id("alice"), 111)
        self.path.write_text('{broken', encoding="utf-8")
        self.assertEqual(mapping.discord_id("alice"), 111)
        with self.assertRaises((ValueError, json.JSONDecodeError)):
            mapping.all_mappings()

    def test_remove_and_missing_remove(self):
        mapping.put("alice", 111)
        self.assertTrue(mapping.remove("ALICE"))
        self.assertFalse(mapping.remove("alice"))
        self.assertEqual(mapping.all_mappings(), {})

    def test_invalid_username_and_id_are_refused(self):
        for username in ("", "\n", "x" * 101):
            with self.subTest(username=username), self.assertRaises(ValueError):
                mapping.put(username, 123)
        self.path.write_text('{"alice":"not-an-id"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            mapping.load(force=True)


class MappingCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_link_command_writes_selected_member_id(self):
        cog = PrinterNotificationsCog(NS())
        ctx = NS(interaction=object(), send=AsyncMock())
        with patch.object(mapping, "put") as put:
            await PrinterNotificationsCog.link_user.callback(cog, ctx, "alice", NS(id=123))
        put.assert_called_once_with("alice", 123)
        self.assertIn("<@123>", ctx.send.await_args.args[0])
        self.assertFalse(ctx.send.await_args.kwargs["allowed_mentions"].everyone)

    async def test_list_command_does_not_enable_mentions(self):
        cog = PrinterNotificationsCog(NS())
        ctx = NS(interaction=object(), send=AsyncMock())
        with patch.object(mapping, "all_mappings", return_value={"alice": 123}):
            await PrinterNotificationsCog.list_links.callback(cog, ctx)
        self.assertIn("<@123>", ctx.send.await_args.args[0])
        self.assertFalse(ctx.send.await_args.kwargs["allowed_mentions"].everyone)


if __name__ == "__main__":
    unittest.main()

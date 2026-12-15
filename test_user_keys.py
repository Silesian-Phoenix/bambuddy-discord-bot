"""Wariant B: klucze API członków, weryfikacja i wybór klienta przy wysyłce."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import user_keys
import user_mapping
from bambuddy_client import BambuddyClient

ME = dict(username="mnowak", permissions=["library:upload", "queue:create", "printers:read"])


class KeyStoreTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        p1 = patch.object(user_keys, "KEYS_FILE", Path(self.tmp.name) / "user_api_keys.json")
        p1.start(); self.addCleanup(p1.stop)
        self.default = BambuddyClient("http://bambuddy.invalid", "service")

    def test_store_is_private_and_lists_without_secrets(self):
        user_keys.put(30, "bb_secret", "mnowak")
        mode = stat.S_IMODE(os.stat(user_keys.KEYS_FILE).st_mode)
        if os.name == "posix":
            self.assertEqual(mode & 0o077, 0)
        self.assertEqual(user_keys.registered(), {"30": "mnowak"})
        self.assertNotIn("bb_secret", str(user_keys.registered()))
        self.assertTrue(user_keys.remove(30)); self.assertFalse(user_keys.remove(30))

    def test_client_for_uses_author_key_or_service(self):
        client, login = user_keys.client_for(30, self.default)
        self.assertIs(client, self.default); self.assertIsNone(login)
        user_keys.put(30, "bb_user", "mnowak")
        client, login = user_keys.client_for(30, self.default)
        self.assertEqual(client.headers["X-API-Key"], "bb_user"); self.assertEqual(login, "mnowak")
        self.assertEqual(client.base_url, self.default.base_url)

    async def verify(self, me=ME, mapped=30, key="bb_user"):
        with patch.object(BambuddyClient, "get_me", AsyncMock(return_value=me)), \
             patch.object(user_mapping, "discord_id", return_value=mapped):
            return await user_keys.verify("http://bambuddy.invalid", key, 30)

    async def test_verify_accepts_own_key(self):
        self.assertEqual(await self.verify(), "mnowak")

    async def test_verify_rejections(self):
        for kwargs in (dict(mapped=99), dict(mapped=None), dict(key=""), dict(key="a b"),
                       dict(me=dict(username="mnowak", permissions=["queue:create"])),
                       dict(me=dict(permissions=ME["permissions"]))):
            with self.subTest(kwargs=kwargs), self.assertRaises(user_keys.KeyError_):
                await self.verify(**kwargs)

    async def test_verify_rejected_by_bambuddy(self):
        with patch.object(BambuddyClient, "get_me", AsyncMock(side_effect=RuntimeError("401"))):
            with self.assertRaises(user_keys.KeyError_):
                await user_keys.verify("http://bambuddy.invalid", "bb_x", 30)


if __name__ == "__main__":
    unittest.main()

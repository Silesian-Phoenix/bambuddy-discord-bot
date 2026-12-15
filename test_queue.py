"""Actual queue callback with offline fixtures; no Discord/printing mutations."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from cogs.commands import CommandsCog
from queue_card import current_activity


class ActivityTests(unittest.TestCase):
    def test_running_external_job(self):
        text = current_activity(dict(connected=True, state="RUNNING", current_print="fixture.3mf",
                                     progress=53.5, remaining_time=150))
        self.assertIn("Teraz drukuje", text)
        self.assertIn("fixture.3mf", text)
        self.assertIn("53.5%", text)
        self.assertIn("2 godz. 30 min", text)

    def test_paused_is_not_running(self):
        text = current_activity(dict(state="PAUSE", current_print="fixture", remaining_time=20))
        self.assertIn("Druk wstrzymany", text)
        self.assertIn("Szacowany czas druku do końca", text)
        self.assertNotIn("Teraz drukuje", text)

    def test_stale_filename_ignored(self):
        for state in ("FINISH", "IDLE", "completed", "finished"):
            with self.subTest(state=state):
                text = current_activity(dict(state=state, current_print="stale.3mf", progress=100))
                self.assertIn("Brak bieżącego wydruku", text)
                self.assertNotIn("stale.3mf", text)
                self.assertNotIn("100%", text)

    def test_offline_stale_running_ignored(self):
        text = current_activity(dict(connected=False, state="RUNNING", current_print="stale.3mf"))
        self.assertIn("offline", text)
        self.assertNotIn("stale.3mf", text)

    def test_empty_and_unknown_not_idle(self):
        for status in (None, {}, [], {"state": "UNKNOWN"}, {"state": "ERROR"}):
            with self.subTest(status=status):
                self.assertIn("⚠️", current_activity(status))
                self.assertNotIn("Brak bieżącego wydruku", current_activity(status))

    def test_zero_values_kept(self):
        text = current_activity(dict(state="PRINTING", progress=0, remaining_time=0))
        self.assertIn("0%", text)
        self.assertIn("0 min", text)
        self.assertIn("Nazwa pliku niedostępna", text)

    def test_invalid_numbers_omitted(self):
        for value in (None, "?", float("nan"), float("inf"), -1, True):
            with self.subTest(value=value):
                text = current_activity(dict(state="RUNNING", progress=value, remaining_time=value))
                self.assertNotIn("Postęp", text)
                self.assertNotIn("Pozostało", text)

    def test_filename_fallback_bounded_and_escaped(self):
        text = current_activity(dict(state="RUNNING", subtask_name="@everyone **" + "x"*5000))
        self.assertLess(len(text), 350)
        self.assertNotIn("@everyone", text)
        self.assertIn(r"\*\*", text)

    def test_waiting_plate(self):
        text = current_activity(dict(state="FINISH", awaiting_plate_clear=True))
        self.assertIn("opróżnienie płyty", text)


class QueueCommandTests(unittest.IsolatedAsyncioTestCase):
    async def render(self, status, queue, slash=True):
        api = NS(get_printer_status=AsyncMock(), get_queue=AsyncMock())
        for mock, result in ((api.get_printer_status, status), (api.get_queue, queue)):
            if isinstance(result, Exception):
                mock.side_effect = result
            else:
                mock.return_value = result
        directory = NS(resolve=AsyncMock(return_value=dict(id=3, name="Leosia", model="X1C")))
        cog = CommandsCog(NS(bambuddy=api, printers=directory))
        ctx = NS(interaction=NS(id=1) if slash else None, defer=AsyncMock(), send=AsyncMock())
        callback = CommandsCog.show_queue.callback
        # Patch the callback's registry even when other suites reload cog modules.
        with patch.object(callback.__globals__["job_registry"], "get_for_queue_item", return_value=None):
            await callback(cog, ctx, "Leosia")
        api.get_printer_status.assert_awaited_once_with("3")
        api.get_queue.assert_awaited_once_with("3")
        if slash:
            ctx.defer.assert_awaited_once_with(ephemeral=True)
        else:
            ctx.defer.assert_not_awaited()
        return [call.kwargs["embed"] for call in ctx.send.await_args_list]

    async def test_running_with_empty_queue(self):
        embeds = await self.render(dict(state="RUNNING", current_print="external.3mf"), [])
        self.assertEqual(len(embeds), 1)
        self.assertIn("external.3mf", embeds[0].description)
        self.assertIn("Oczekujące (0)", embeds[0].description)
        self.assertIn("Brak oczekujących", embeds[0].description)

    async def test_active_before_pending_and_numbering_unchanged(self):
        queue = [dict(id=21, library_file_name="next.3mf")]
        embed = (await self.render(dict(state="RUNNING", current_print="active.3mf"), queue))[0]
        self.assertLess(embed.description.index("active.3mf"), embed.description.index("next.3mf"))
        self.assertIn("**1.** next.3mf", embed.description)
        self.assertIn("ID 21", embed.description)
        self.assertEqual(embed.title, "🖨️ Leosia (X1C) · Kolejka")

    async def test_prefix_idle_empty(self):
        embed = (await self.render(dict(state="IDLE"), [], slash=False))[0]
        self.assertIn("Brak bieżącego wydruku", embed.description)
        self.assertIn("Brak oczekujących", embed.description)

    async def test_status_error_keeps_pending(self):
        embed = (await self.render(TimeoutError("private details"), [dict(id=1, archive_name="next")]))[0]
        self.assertIn("Nie udało się odczytać stanu", embed.description)
        self.assertIn("**1.** next", embed.description)
        self.assertNotIn("private details", embed.description)

    async def test_queue_error_keeps_current(self):
        embed = (await self.render(dict(state="RUNNING", current_print="active"), RuntimeError("private details")))[0]
        self.assertIn("active", embed.description)
        self.assertIn("Nie udało się odczytać kolejki", embed.description)
        self.assertNotIn("Brak oczekujących", embed.description)
        self.assertNotIn("private details", embed.description)

    async def test_both_reads_fail(self):
        embed = (await self.render(TimeoutError(), TimeoutError()))[0]
        self.assertEqual(embed.description.count("⚠️"), 2)

    async def test_pagination_and_discord_bounds(self):
        queue = [dict(id=i, library_file_name="*"*3000) for i in range(1, 23)]
        embeds = await self.render(dict(state="RUNNING", current_print="*"*3000), queue)
        self.assertEqual(len(embeds), 3)
        self.assertIn("**11.**", embeds[1].description)
        self.assertIn("**22.**", embeds[2].description)
        self.assertNotIn("Teraz drukuje", embeds[1].description)
        for embed in embeds:
            self.assertLessEqual(len(embed.description), 4096)
            self.assertLessEqual(len(embed), 6000)


if __name__ == "__main__":
    unittest.main()

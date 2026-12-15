"""Queue ordering payload, upload provenance, honest ETA and cancellation details."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import job_registry as jr
from bambuddy_client import BambuddyClient
from cards import job_card
from cogs.monitor import MonitorCog
from job_details import cancellation_detail, discord_upload_name, timestamp
from queue_card import queue_estimate
from test_bot import PipelineTests, request


class QueuePayloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_appends_without_asap_priority_or_manual_start(self):
        response = NS(raise_for_status=Mock(), json=AsyncMock(return_value=dict(id=9)))
        # Magic methods must be on a mock's class, not a SimpleNamespace instance.
        from unittest.mock import MagicMock
        response_context = MagicMock()
        response_context.__aenter__ = AsyncMock(return_value=response)
        session = NS(post=Mock(return_value=response_context))
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=session)
        with patch("bambuddy_client.aiohttp.ClientSession", return_value=context):
            client = BambuddyClient("https://invalid.example", "synthetic")
            await client.add_to_queue("3", "7", "part.gcode.3mf", ams_mapping=[2])
        payload = session.post.call_args.kwargs["json"]
        self.assertIs(payload["insert_at_top"], False)
        self.assertNotIn("insert_position", payload)
        self.assertIs(payload["manual_start"], False)
        self.assertIsNone(payload["scheduled_time"])
        self.assertEqual(payload["ams_mapping"], [2])
        self.assertNotIn("created_by_username", payload)
        self.assertNotIn("skip_filament_check", payload)


class DetailTests(unittest.TestCase):
    def test_upload_name_identifies_bot_and_keeps_extension(self):
        self.assertEqual(discord_upload_name("part.gcode.3mf"), "[Discord] part.gcode.3mf")
        self.assertEqual(discord_upload_name("[Discord] part.gcode.3mf"), "[Discord] part.gcode.3mf")

    def test_upload_name_bounded_no_paths_or_control_characters(self):
        self.assertEqual(discord_upload_name("C:\\folder\\part\n.gcode.3mf"), "[Discord] part_.gcode.3mf")
        name = discord_upload_name("ą"*400 + ".gcode.3mf")
        self.assertLessEqual(len(name.encode("utf-8")), 255)
        self.assertTrue(name.endswith(".gcode.3mf"))

    def test_pending_cancel_not_described_as_interrupted_print(self):
        text = cancellation_detail(dict(queue_started_at=None))
        self.assertIn("przed rozpoczęciem", text)
        self.assertIn("panel WWW lub API", text)
        self.assertIn("nie podaje osoby", text)

    def test_started_cancel_not_described_as_pending(self):
        for item in ({"queue_started_at":"2026-08-28T12:00:00Z"}, {"notified_start":True, "queue_started_at":None}):
            self.assertIn("rozpoczęte zadanie", cancellation_detail(item))
            self.assertNotIn("przed rozpoczęciem", cancellation_detail(item))

    def test_missing_history_not_assumed_never_started(self):
        self.assertIn("brak danych", cancellation_detail({}))

    def test_timestamp_parse_and_bad_value(self):
        self.assertEqual(timestamp("2026-08-28T14:00:00+02:00"), timestamp("2026-08-28T12:00:00Z"))
        for value in (None, "not a time", 123):
            self.assertIsNone(timestamp(value))

    def test_cancellation_card_has_precise_status_and_time(self):
        job = dict(request(), state="cancelled", queue_id="124", printer_name="Leosia",
                   queue_started_at=None, queue_completed_at="2026-08-28T11:55:03Z")
        embed = job_card(job)
        self.assertEqual(embed.title, "⚪ Zadanie anulowane")
        fields = {f.name:f.value for f in embed.fields}
        self.assertIn("przed rozpoczęciem", fields["Szczegóły anulowania"])
        self.assertIn("<t:", fields["Czas zmiany w Bambuddy"])


class EstimateTests(unittest.TestCase):
    now = 1700000000

    def estimate(self, status, queue):
        return queue_estimate(status, queue, now=self.now)

    def test_current_plus_all_pending(self):
        text = self.estimate(dict(state="RUNNING", remaining_time=10), [dict(print_time_seconds=3600), dict(print_time_seconds=1800)])
        self.assertIn(f"<t:{self.now+6000}:F>", text)
        self.assertIn("1 godz. 40 min", text)
        self.assertIn("opróżniania płyt", text)

    def test_active_without_pending(self):
        self.assertIn(f"<t:{self.now+600}:F>", self.estimate(dict(state="RUNNING", remaining_time=10), []))

    def test_idle_does_not_count_stale_remaining(self):
        text = self.estimate(dict(state="FINISH", remaining_time=1000), [dict(print_time_seconds=60)])
        self.assertIn(f"<t:{self.now+60}:F>", text)

    def test_empty_idle_not_physical_plate_confirmation(self):
        text = self.estimate(dict(state="IDLE"), [])
        self.assertIn("Nie potwierdza to fizycznie pustej płyty", text)
        self.assertNotIn("<t:", text)

    def test_future_scheduled_start_included(self):
        from datetime import datetime, timezone
        scheduled = datetime.fromtimestamp(self.now+3600, timezone.utc).isoformat()
        text = self.estimate(dict(state="IDLE"), [dict(print_time_seconds=600, scheduled_time=scheduled)])
        self.assertIn(f"<t:{self.now+4200}:F>", text)

    def test_missing_or_zero_pending_duration_is_not_ignored(self):
        for duration in (None, 0, -10, "oops"):
            text = self.estimate(dict(state="IDLE"), [dict(print_time_seconds=duration)])
            self.assertNotIn("<t:", text)
            self.assertIn("Brak czasu druku", text)

    def test_no_active_remaining_no_false_eta(self):
        text = self.estimate(dict(state="RUNNING"), [dict(print_time_seconds=600)])
        self.assertNotIn("<t:", text)

    def test_paused_manual_blocked_or_dynamic_jobs_no_wallclock_claim(self):
        for status, extra in (("PAUSE", {}), ("RUNNING", {"manual_start":True}),
                              ("RUNNING", {"waiting_reason":"offline"}),
                              ("RUNNING", {"require_previous_success":True}),
                              ("RUNNING", {"printer_id":None})):
            text = self.estimate(dict(state=status, remaining_time=10), [dict(print_time_seconds=600) | extra])
            self.assertIn("Sam druk", text)
            self.assertNotIn("<t:", text)

    def test_offline_or_failed_no_wallclock_claim(self):
        for status in (None, {}, {"state":"RUNNING", "connected":False}, {"state":"FAILED"}):
            self.assertNotIn("<t:", self.estimate(status, []))

    def test_bad_schedule_no_wallclock_claim(self):
        text = self.estimate(dict(state="IDLE"), [dict(print_time_seconds=600, scheduled_time="bad")])
        self.assertNotIn("<t:", text)

    def test_overflow_no_wallclock_claim(self):
        text = self.estimate(dict(state="RUNNING", remaining_time=1e308), [])
        self.assertNotIn("<t:", text)


class PipelineDetailsTests(PipelineTests):
    async def test_new_upload_name_visible_in_bambuddy_only(self):
        self.assertEqual(await self.run_job(), "queued")
        self.assertEqual(self.client.upload_file.await_args.args[1], "[Discord] part.v2.gcode.3mf")
        self.assertEqual(jr.get(123)["filename"], "part.v2.gcode.3mf")
        self.assertEqual(jr.get(123)["source"], "discord")

    async def test_web_cancel_notification_carries_file_printer_id_and_timestamp(self):
        job = dict(request(), queue_id="9", printer_id="1", printer_name="Leosia", notified_finish=False)
        jr.put(123, job)
        self.client.get_printer_status = AsyncMock(return_value=dict(state="RUNNING"))
        self.client.get_queue_item = AsyncMock(return_value=dict(id=9, printer_id=1, status="cancelled",
            started_at=None, completed_at="2026-08-28T11:55:03Z"))
        monitor = object.__new__(MonitorCog)
        monitor.bot = NS(bambuddy=self.client, get_cog=Mock(return_value=None), get_channel=Mock(return_value=self.thread))
        monitor._last_edit={}; monitor._last_state={}; monitor._signatures={}
        await monitor.poll_once()
        text = self.thread.send.await_args.args[0]
        self.assertIn("zadanie #9 anulowane", text)
        self.assertIn("part.v2.gcode.3mf", text)
        self.assertIn("Leosia", text)
        self.assertIn("przed rozpoczęciem", text)
        self.assertIn("<t:", text)
        self.assertTrue(jr.get(123)["notified_finish"])
        self.assertIsNone(jr.get(123)["queue_started_at"])
        self.assertEqual(self.thread.send.await_count, 1)
        await monitor.poll_once()
        self.assertEqual(self.thread.send.await_count, 1)


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for cls in (QueuePayloadTests, DetailTests, EstimateTests):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    for name in PipelineDetailsTests.__dict__:
        if name.startswith("test_"):
            suite.addTest(PipelineDetailsTests(name))
    return suite


if __name__ == "__main__":
    unittest.main()

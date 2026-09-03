"""Independent notifier regression tests; no live API, camera or Discord writes."""
import asyncio
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import printer_notifier as pn


def state():
    return {'meta':{'baseline':1000,'history_cursor':1000},'printers':{},'events':{},'seen':{}}


def status(**kw):
    return dict(name='Bambi',connected=True,state='FINISH',hms_errors=[],current_print='part.gcode.3mf',remaining_time=86,**kw)


def sample(s,**changes):
    values=status();values.update(changes)
    pn.observe(s,'4',values,changes.get('identity'), 'alice',1100)


def row(**changes):
    return dict(id=12,printer_id=4,printer_name='Bambi',archive_id=22,status='completed',
                started_at=pn.iso(1100),completed_at=pn.iso(1200),created_at=pn.iso(1200),
                print_name='Z-axis_pulley_PET.gcode.3mf',created_by_username='alice',duration_seconds=9790,
                filament_used_grams=57.5,**changes)


def kinds(s):
    return [r['payload']['event'] for r in s['events'].values()]


class DetectionTests(unittest.TestCase):
    def test_first_snapshot_does_not_spam(self):
        s=state();sample(s,state='RUNNING',identity='22:900',hms_errors=[{'code':'E','message':'old'}])
        self.assertEqual(kinds(s),[])

    def test_start_once_with_name_user_and_correct_minutes(self):
        s=state();sample(s);sample(s,state='RUNNING',identity='22:1100')
        sample(s,state='RUNNING',identity='22:1100')
        self.assertEqual(kinds(s),['print_start'])
        p=next(iter(s['events'].values()))['payload']
        self.assertEqual(p['remaining_time'],'1h 26m');self.assertEqual(p['username'],'alice')

    def test_delayed_archive_identity_does_not_duplicate_start(self):
        s=state();sample(s);sample(s,state='RUNNING');sample(s,state='RUNNING',identity='22:1100')
        self.assertEqual(kinds(s),['print_start'])

    def test_pause_and_offline_never_complete_a_print(self):
        s=state();sample(s,state='RUNNING',identity='22:1100')
        for value in ('PAUSE','OFFLINE','FAILED','FINISH','IDLE'):
            sample(s,state=value)
        self.assertNotIn('print_complete',kinds(s));self.assertNotIn('print_failed',kinds(s))

    def test_offline_debounce_and_online_recovery(self):
        s=state();sample(s,state='RUNNING',identity='22:1100')
        sample(s,connected=False);sample(s);self.assertEqual(kinds(s),[])
        sample(s,connected=False);sample(s,connected=False)
        sample(s,connected=True);sample(s,connected=True)
        self.assertEqual(kinds(s),['printer_offline','printer_online'])

    def test_disconnect_retains_active_identity(self):
        s=state();sample(s,state='RUNNING',identity='22:1100')
        sample(s,connected=False);sample(s,connected=False)
        sample(s,state='RUNNING',identity='22:1100');sample(s,state='RUNNING',identity='22:1100')
        self.assertNotIn('print_start',kinds(s))

    def test_new_hms_error_once_and_can_recur_after_clear(self):
        s=state();sample(s)
        for _ in range(2):sample(s,hms_errors=[{'code':'123','description':'Door problem'}])
        sample(s);sample(s,hms_errors=[{'code':'123','description':'Door problem'}])
        self.assertEqual(kinds(s),['printer_error','printer_error'])

    def test_confirmed_cancel_is_not_failed_or_completed(self):
        for terminal in ('cancelled','canceled','aborted'):
            s=state();sample(s)
            r=row();r['status']=terminal;r['started_at']=pn.iso(900)
            pn.history_events(s,[r],1300)
            self.assertEqual(kinds(s),['print_cancelled'])

    def test_history_failure_and_success_are_explicit(self):
        for status_name,kind in (('failed','print_failed'),('completed','print_complete')):
            s=state();sample(s);r=row();r.update(status=status_name,started_at=pn.iso(900))
            pn.history_events(s,[r],1300);pn.history_events(s,[r],1301)
            self.assertEqual(kinds(s),[kind])

    def test_history_recovers_short_print_start_and_end(self):
        s=state();sample(s);pn.history_events(s,[row()],1300)
        self.assertEqual(kinds(s),['print_start','print_complete'])

    def test_live_start_and_history_do_not_duplicate(self):
        s=state();sample(s);sample(s,state='RUNNING',identity='22:1100.0')
        pn.history_events(s,[row()],1300)
        self.assertEqual(kinds(s),['print_start','print_complete'])

    def test_start_without_archive_identity_deduplicates_against_history(self):
        s=state();sample(s);sample(s,state='RUNNING',current_print='Z-axis_pulley_PET')
        pn.history_events(s,[row()],1300)
        self.assertEqual(kinds(s),['print_start','print_complete'])

    def test_old_history_and_unknown_printer_not_announced(self):
        s=state();sample(s);r=row();r['created_at']=pn.iso(900)
        pn.history_events(s,[r],1300);r=row();r['printer_id']=999
        pn.history_events(s,[r],1300);self.assertEqual(kinds(s),[])

    def test_reprint_same_archive_new_started_time_is_new_start(self):
        s=state();sample(s,state='RUNNING',identity='22:1100')
        sample(s,state='RUNNING',identity='22:1500')
        self.assertEqual(kinds(s),['print_start'])

    def test_embed_matches_reference_and_escapes_mentions(self):
        s=state();sample(s);r=row();r['started_at']=pn.iso(900)
        pn.history_events(s,[r],1300);p=next(iter(s['events'].values()))['payload']
        p['username']='@everyone'
        with patch.object(pn.user_mapping,'discord_id',return_value=None):e=pn.printer_embed(p,'x'*64)
        self.assertEqual(e.title,'Druk zakończony')
        self.assertIn('**Drukarka:** **Bambi**',e.description)
        self.assertIn('**Czas:** 2h 43m',e.description)
        self.assertIn('**Filament:** 57.5 g',e.description)
        self.assertNotIn('@everyone',e.description)
        self.assertIn('Z-axis pulley PET',e.description)

    def test_embed_uses_mapped_discord_identity_without_ping(self):
        payload=dict(event='print_start',printer='Bambi',filename='part.gcode.3mf',
                     username='alice',timestamp=pn.iso(1100),photo_note='Zdjęcie bieżące')
        with patch.object(pn.user_mapping,'discord_id',return_value=123456789):
            embed=pn.printer_embed(payload,'x'*64)
        self.assertIn('**Użytkownik:** <@123456789> · Bambuddy: alice',embed.description)
        self.assertEqual(embed.footer.text,'Zdjęcie bieżące • zdarzenie '+'x'*20)

    def test_missing_duration_is_not_zero_or_crash(self):
        self.assertEqual(pn.time_text(None),'brak danych')


class PersistenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'state.json'
        self.store=pn.Store(self.path)

    async def test_disk_failure_does_not_advance_memory(self):
        before=copy.deepcopy(self.store.state)
        with patch.object(pn.storage,'write',side_effect=OSError):
            with self.assertRaises(OSError):await self.store.change(lambda s:s['meta'].update(baseline=2))
        self.assertEqual(before,self.store.state)

    async def test_restart_preserves_detected_events_and_dedup(self):
        def detect(s):
            s['meta'].update(baseline=1000,history_cursor=1000)
            sample(s);sample(s,state='RUNNING',identity='22:1100')
        await self.store.change(detect)
        restarted=pn.Store(self.path)
        await restarted.change(lambda s:sample(s,state='RUNNING',identity='22:1100'))
        self.assertEqual(kinds(restarted.state),['print_start'])

    async def test_bad_state_refused(self):
        self.path.write_text('{"broken":{}}')
        with self.assertRaises(ValueError):pn.Store(self.path)

    async def test_timeout_is_not_offline_and_history_cursor_not_advanced(self):
        self.store.state=state();sample(self.store.state,state='RUNNING')
        async def get(path):
            if path=='/printers/':return [{'id':4,'name':'Bambi'}]
            raise TimeoutError()
        api=NS(get=get,history=AsyncMock(side_effect=TimeoutError()))
        engine=pn.Engine(api,self.store)
        with patch.object(pn.maintenance,'active',return_value=False):await engine.poll()
        self.assertEqual(kinds(self.store.state),[])
        self.assertEqual(self.store.state['meta']['history_cursor'],1000)
        self.assertEqual(engine.last_error,'TimeoutError')

    async def test_maintenance_prevents_reads(self):
        api=NS(get=AsyncMock(),history=AsyncMock())
        with patch.object(pn.maintenance,'active',return_value=True):await pn.Engine(api,self.store).poll()
        api.get.assert_not_awaited()


class PhotoTests(unittest.IsolatedAsyncioTestCase):
    async def test_archive_photo_must_belong_to_same_run(self):
        api=pn.ReadAPI(NS(base_url='http://invalid',headers={}))
        api.get=AsyncMock(return_value=dict(started_at=pn.iso(999),status='completed',photos=['finish_20260828_141840_abcdef.jpg']))
        api.picture=AsyncMock(return_value=b'photo')
        payload=dict(archive_id=22,started_at=pn.iso(1100),timestamp='2026-08-28T12:18:40+00:00')
        self.assertIsNone(await api.finish_photo(payload))
        api.picture.assert_not_awaited()
        api.get.return_value['started_at']=pn.iso(1100)
        self.assertEqual(await api.finish_photo(payload),b'photo')
        payload['timestamp']='2026-08-28T16:18:40+00:00'
        self.assertIsNone(await api.finish_photo(payload))

    async def test_photo_metadata_cannot_redirect_to_arbitrary_url(self):
        api=pn.ReadAPI(NS(base_url='http://invalid',headers={}))
        api.get=AsyncMock(return_value=dict(started_at=pn.iso(1100),status='completed',photos=['http://elsewhere/secret','../../secret']))
        api.picture=AsyncMock()
        self.assertIsNone(await api.finish_photo(dict(archive_id=22,started_at=pn.iso(1100))))
        api.picture.assert_not_awaited()

    async def test_photo_failure_still_delivers_text(self):
        api=NS(snapshot=AsyncMock(side_effect=TimeoutError()),finish_photo=AsyncMock(return_value=None))
        d=pn.Delivery(NS(),42,NS(),api)
        record=dict(state='pending',payload=dict(event='print_complete',timestamp=pn.iso(pn.time.time()),printer_id='4'))
        with patch.object(pn.NotificationRelay,'deliver',new_callable=AsyncMock) as deliver:
            await d.deliver('x',record)
        self.assertEqual(deliver.await_args.args[1]['payload']['photo_note'],'Bez zdjęcia')

    async def test_historical_event_does_not_use_current_camera(self):
        api=NS(snapshot=AsyncMock(),finish_photo=AsyncMock(return_value=None))
        d=pn.Delivery(NS(),42,NS(),api)
        record=dict(state='pending',payload=dict(event='print_complete',timestamp=pn.iso(100),printer_id='4'))
        with patch.object(pn.NotificationRelay,'deliver',new_callable=AsyncMock):await d.deliver('x',record)
        api.snapshot.assert_not_awaited()


class MentionTests(unittest.TestCase):
    def setUp(self):
        self.delivery=pn.Delivery(NS(),42,NS(),NS())

    def test_mapped_user_gets_content_and_exact_user_allowlist(self):
        payload={'username':'alice'}
        with patch.object(pn.user_mapping,'discord_id',return_value=123):
            self.assertEqual(self.delivery.message_content(payload,'key'),'<@123>')
            policy=self.delivery.allowed_mentions(payload,'key').to_dict()
        self.assertEqual(policy.get('users'),[123])
        self.assertNotIn('roles',policy)
        self.assertNotIn('everyone',policy.get('parse',[]))

    def test_unmapped_user_has_no_ping(self):
        with patch.object(pn.user_mapping,'discord_id',return_value=None):
            self.assertIsNone(self.delivery.message_content({'username':'alice'},'key'))
            self.assertEqual(self.delivery.allowed_mentions({'username':'alice'},'key').to_dict()['parse'],[])


if __name__=='__main__':unittest.main()

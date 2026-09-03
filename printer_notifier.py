"""Independent read-only REST notifier. Never infers a print outcome from telemetry."""
import asyncio
import base64
import copy
import hashlib
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp
import discord

import maintenance
import storage
import user_mapping
from cards import safe
from notification_relay import NotificationRelay

log = logging.getLogger('bambuddy-bot')
STATE_FILE = Path(__file__).with_name('printer_notifications.json')
TERMINAL = {'completed':'print_complete', 'cancelled':'print_cancelled',
            'canceled':'print_cancelled', 'aborted':'print_cancelled', 'failed':'print_failed'}
ACTIVE = {'running', 'printing', 'prepare', 'preparing', 'pause', 'paused'}
PHOTO_EVENTS = {'print_start','print_complete','print_cancelled','print_failed','printer_error'}


def epoch(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def time_text(seconds):
    try:
        minutes = max(0,int(float(seconds)/60))
    except (TypeError,ValueError,OverflowError):
        return 'brak danych'
    hours,minutes = divmod(minutes,60)
    return f'{hours}h {minutes:02d}m' if hours else f'{minutes}m'


def printer_embed(payload, key):
    titles = {'print_start':('Druk rozpoczęty',0x57A64E), 'print_complete':('Druk zakończony',0x57A64E),
              'print_cancelled':('Druk anulowany',0xF0B232), 'print_failed':('Błąd wydruku',0xDA373C),
              'printer_error':('Błąd drukarki',0xDA373C), 'printer_offline':('Drukarka offline',0x747F8D),
              'printer_online':('Drukarka online',0x57A64E)}
    title,color = titles[payload['event']]
    filename = re.sub(r'(\.gcode\.3mf|\.3mf|\.gcode)$','',str(payload.get('filename','')),flags=re.I).replace('_',' ')
    printer = safe(payload.get('printer','Drukarka'),100)
    lines = [f'**Drukarka:** **{printer}**']
    if filename:
        lines.append('**Plik:** '+safe(filename,240))
    for key_name,label in (('remaining_time','Szacowany czas'),('duration','Czas'),
                           ('filament','Filament'),('reason','Powód'),('error_detail','Szczegóły')):
        if payload.get(key_name):lines.append(f'**{label}:** '+safe(payload[key_name],600))
    username = payload.get('username')
    if username:
        mapped = user_mapping.discord_id(username)
        if mapped:
            lines.append(f'**Użytkownik:** <@{mapped}> · Bambuddy: '+safe(username,100))
        else:
            lines.append('**Użytkownik:** '+safe(username,100))
    if payload['event'] in ('printer_error','printer_online','printer_offline'):
        lines.append(safe(payload.get('message',''),500))
    e = discord.Embed(title=title,description='\n'.join(lines)[:3500],color=color)
    ts = epoch(payload.get('timestamp'))
    if ts is not None:e.timestamp = datetime.fromtimestamp(ts,timezone.utc)
    note = payload.get('photo_note') or 'Monitor API Bambuddy'
    e.set_footer(text=f'{note} • zdarzenie {key[:20]}')
    return e


def print_name(value):
    return re.sub(r'(\.gcode\.3mf|\.3mf|\.gcode)$','',str(value or ''),flags=re.I)


class ReadAPI:
    """Only GET plus camera-token minting. No control, queue writes or webhooks."""
    def __init__(self, client):
        self.base = client.base_url + '/api/v1'
        self.headers = client.headers

    async def get(self, path, params=None):
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self.base+path, params=params, allow_redirects=False) as response:
                response.raise_for_status()
                return await response.json()

    async def history(self, since):
        # Fixed upper boundary prevents offset shifts as new entries arrive.
        end = time.time()
        rows = {}
        for offset in range(0, 25000, 500):
            page = await self.get('/print-log/', dict(date_from=iso(since), date_to=iso(end),
                                                    limit=500, offset=offset, sort_dir='asc'))
            if not isinstance(page, dict) or not isinstance(page.get('items'), list):
                raise ValueError('Invalid print history')
            for row in page['items']:
                if not isinstance(row, dict) or not isinstance(row.get('id'), int):
                    raise ValueError('Invalid print identity')
                rows[row['id']] = row
            if offset+len(page['items']) >= page['total']:
                return list(rows.values()), end
            if not page['items']:
                raise ValueError('Incomplete print history')
        raise ValueError('History catch-up exceeds safety limit; cursor not advanced')

    async def picture(self, path):
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.post(self.base+'/printers/camera/stream-token', allow_redirects=False) as response:
                response.raise_for_status()
                token = (await response.json())['token']
            async with session.get(self.base+path,
                                   params={'token':token}, allow_redirects=False) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > 2_000_000:
                        raise ValueError('Snapshot too large')
                if not (data.startswith(b'\xff\xd8\xff') or data.startswith(b'\x89PNG\r\n\x1a\n')):
                    raise ValueError('Not a snapshot')
                return bytes(data)

    async def snapshot(self,pid):
        return await self.picture(f'/printers/{int(pid)}/camera/snapshot')

    async def finish_photo(self,payload):
        aid = payload.get('archive_id')
        if not aid or not payload.get('started_at'):
            return None
        archive = await self.get(f'/archives/{int(aid)}')
        # Reprints can reuse an archive. Never attach a different run's photo.
        if (epoch(archive.get('started_at')) != epoch(payload['started_at']) or
                str(archive.get('status','')).lower() not in TERMINAL):
            return None
        photos = []
        ended = epoch(payload.get('timestamp'))
        for name in archive.get('photos',[]):
            match = re.fullmatch(r'finish_(\d{8}_\d{6})_[a-fA-F0-9]+\.jpg',name) if isinstance(name,str) else None
            if not match or ended is None:
                continue
            try:
                taken = datetime.strptime(match[1],'%Y%m%d_%H%M%S').replace(tzinfo=ZoneInfo('Europe/Warsaw')).timestamp()
            except ValueError:
                continue
            # This installation names archive photos in Europe/Warsaw time.
            # A previous run's photo must not be reused while the new one is saving.
            if abs(taken-ended) < 120:
                photos.append(name)
        if not photos:
            return None
        return await self.picture(f'/archives/{int(aid)}/photos/{sorted(photos)[-1]}')


class Store:
    """Atomic state + outbox transaction: no loss window between detection and enqueue."""
    def __init__(self, path=STATE_FILE):
        self.path = path
        self.lock = asyncio.Lock()
        if path.is_symlink():
            raise ValueError('Notifier state cannot be a symlink')
        self.state = storage.read(path) or {'meta':{}, 'printers':{}, 'events':{}, 'seen':{}}
        if set(self.state) != {'meta','printers','events','seen'}:
            raise ValueError('Unknown notifier state format')
        if any(r.get('state') not in ('pending','sending','sent') or not isinstance(r.get('payload'),dict)
               for r in self.data.values()):
            raise ValueError('Invalid notifier outbox')

    @property
    def data(self):
        return self.state['events']

    async def change(self, fn):
        async with self.lock:
            updated = copy.deepcopy(self.state)
            fn(updated)
            storage.write(self.path, updated)
            self.state = updated

    async def update(self, key, **changes):
        await self.change(lambda s:s['events'][key].update(changes))


def enqueue(state, identity, event, pid, name, now, **fields):
    key = hashlib.sha256(identity.encode()).hexdigest()
    if key in state['events']:
        return
    if sum(r['state'] != 'sent' for r in state['events'].values()) >= 1000:
        raise ValueError('Notifier outbox full; state not advanced')
    payload = dict(source='Bambuddy',event=event,timestamp=iso(now),printer_id=str(pid),
                   printer=name, **{k:v for k,v in fields.items() if v is not None})
    state['events'][key] = dict(state='pending',payload=payload,received_at=now,attempts=0)


def errors(status):
    result = {}
    for error in status.get('hms_errors') or []:
        if isinstance(error,dict):
            code = str(error.get('code') or error.get('attr') or error.get('message') or error.get('description') or '')
            detail = str(error.get('description') or error.get('message') or code)
        else:
            code = detail = str(error)
        if code:
            result[code[:150]] = detail[:800]
    return result


def observe(state, pid, status, identity, username, now):
    name = status.get('name') or f'Drukarka {pid}'
    connected = status.get('connected')
    if not isinstance(connected,bool):
        raise ValueError('Missing connectivity telemetry')
    active = str(status.get('state','')).lower() in ACTIVE
    current = state['printers'].get(pid)
    if current is None:
        # Baseline on first installation: do not announce existing prints as new.
        state['printers'][pid] = dict(name=name,connected=connected,candidate=connected,count=0,
                                     active=active,identity=identity,errors=list(errors(status)),seq=0)
        return
    current['name'] = name
    if connected == current['connected']:
        current['count'] = 0
    else:
        current['count'] = current.get('count',0)+1 if current.get('candidate') == connected else 1
        current['candidate'] = connected
        if current['count'] >= 2:
            current['connected'] = connected
            current['count'] = 0
            current['seq'] += 1
            enqueue(state,f'connect:{pid}:{current["seq"]}',
                    'printer_online' if connected else 'printer_offline',pid,name,now,
                    message='Drukarka ponownie połączona z Bambuddy.' if connected else 'Bambuddy potwierdza brak połączenia z drukarką.')
    if not connected:
        return  # Preserve active print/error identity during an outage.
    new_run = active and (not current['active'] or
                         bool(identity and current.get('identity') and identity != current['identity']))
    if new_run:
        current['seq'] += 1
        current['run_event'] = f'start:{pid}:{identity or current["seq"]}'
        current['start_at'] = now
        current['start_name'] = print_name(status.get('current_print') or status.get('subtask_name'))
        enqueue(state,current['run_event'],'print_start',pid,name,now,
                message='Rozpoczęto wydruk.',filename=status.get('current_print') or status.get('subtask_name') or 'Nazwa niedostępna',
                username=username or 'Autor nieznany w Bambuddy',
                remaining_time=time_text(status.get('remaining_time')*60 if isinstance(status.get('remaining_time'),(int,float)) else None))
        if identity:state['seen']['start:'+identity] = {'at':now}
    current['active'] = active
    # Delayed archive creation enriches identity without creating a second start.
    current['identity'] = identity if active else None
    if active and identity:
        state['seen']['start:'+identity] = {'at':now}
    current['username'] = username
    fresh = errors(status)
    added = {k:v for k,v in fresh.items() if k not in current.get('errors',[])}
    if added:
        current['seq'] += 1
        enqueue(state,f'error:{pid}:{current["seq"]}','printer_error',pid,name,now,
                message='Drukarka zgłosiła błąd. To nie oznacza automatycznie zakończenia wydruku.',
                filename=status.get('current_print') or None,
                error_detail='\n'.join(f'{k}: {v}' for k,v in added.items())[:2000])
    current['errors'] = list(fresh)


def history_events(state, rows, now):
    for row in sorted(rows,key=lambda r:r['id']):
        key = str(row['id'])
        kind = TERMINAL.get(str(row.get('status','')).lower())
        if key in state['seen'] or kind is None:
            continue
        # User edits of an old classification do not generate new print events.
        created = epoch(row.get('created_at'))
        if created is None or created < state['meta']['baseline']:
            continue
        pid = str(row.get('printer_id') or '')
        if pid not in state['printers']:
            continue  # Not part of the readable printer catalog.
        name = row.get('printer_name') or state['printers'][pid]['name']
        started = epoch(row.get('started_at'))
        identity = f'{row.get("archive_id")}:{started}'
        device = state['printers'][pid]
        observed_start = (started is not None and abs(started-device.get('start_at',-1000000)) < 120 and
                          print_name(row.get('print_name')) == device.get('start_name'))
        # A complete short print may fit between polls. History recovers its start.
        if (started is not None and started >= state['meta']['baseline'] and
                'start:'+identity not in state['seen'] and not observed_start):
            enqueue(state,'history-start:'+key,'print_start',pid,name,started,
                    message='Rozpoczęcie odtworzone z historii API.',filename=row.get('print_name'),
                    username=row.get('created_by_username') or 'Autor nieznany w Bambuddy')
            state['seen']['start:'+identity] = {'at':now}
        labels = {'print_complete':'Wydruk zakończony pomyślnie.',
                  'print_cancelled':'Wydruk anulowany / przerwany — potwierdzone w historii Bambuddy.',
                  'print_failed':'Wydruk zakończył się błędem — potwierdzone w historii Bambuddy.'}
        enqueue(state,'log:'+key,kind,pid,name,epoch(row.get('completed_at')) or created,
                message=labels[kind],filename=row.get('print_name') or 'Nazwa niedostępna',
                username=row.get('created_by_username') or 'Autor nieznany w Bambuddy',
                duration=time_text(row.get('duration_seconds')),
                filament=f"{row['filament_used_grams']:g} g" if isinstance(row.get('filament_used_grams'),(int,float)) else None,
                reason=row.get('failure_reason'),print_log_id=key,archive_id=row.get('archive_id'),started_at=row.get('started_at'))
        state['seen'][key] = {'at':now}


class Engine:
    def __init__(self, api, store):
        self.api, self.store = api, store
        self.last_ok = None
        self.last_error = None

    async def poll(self):
        if maintenance.active():
            return
        now = time.time()
        devices = await self.api.get('/printers/')
        if not isinstance(devices,list):
            raise ValueError('Invalid printer catalog')
        samples = {}
        failures = []
        for device in devices:
            pid = str(int(device['id']))
            try:
                status = await self.api.get(f'/printers/{pid}/status')
                status['name'] = device.get('name') or status.get('name')
                identity = None
                username = None
                if status.get('connected') and str(status.get('state','')).lower() in ACTIVE:
                    try:
                        user = await self.api.get(f'/printers/{pid}/current-print-user')
                        username = user.get('username')
                    except Exception:
                        pass
                    aid = status.get('current_archive_id')
                    if aid:
                        try:
                            archive = await self.api.get(f'/archives/{int(aid)}')
                            if archive.get('started_at'):
                                identity = f'{aid}:{epoch(archive["started_at"])}'
                        except Exception:
                            pass
                samples[pid] = (status,identity,username)
            except Exception as exc:
                failures.append(type(exc).__name__)
        since = self.store.state['meta'].get('history_cursor',now)-60
        history_ok = True
        try:
            rows, boundary = await self.api.history(since)
        except Exception as exc:
            history_ok = False
            rows,boundary = [],since
            failures.append(type(exc).__name__)
        if maintenance.active():
            return
        def commit(state):
            if not state['meta']:
                if failures:
                    raise ValueError('Baseline requires all initial reads to succeed')
                state['meta'] = dict(baseline=now,history_cursor=now)
            for pid,(status,identity,username) in samples.items():
                observe(state,pid,status,identity,username,now)
            history_events(state,rows,now)
            if history_ok:
                state['meta']['history_cursor'] = boundary
            # One week of dedup history; cursor catch-up uses a one-minute overlap.
            state['seen'] = {k:v for k,v in state['seen'].items() if now-v['at']<7*86400}
            state['events'] = {k:v for k,v in state['events'].items()
                               if v['state']!='sent' or now-v.get('sent_at',now)<7*86400}
        await self.store.change(commit)
        self.last_error = ','.join(sorted(set(failures))) or None
        if not failures:
            self.last_ok = now


class Delivery(NotificationRelay):
    """Reuse reliable Discord delivery without opening the webhook receiver."""
    def __init__(self, bot, channel_id, store, api):
        super().__init__(bot, {'channel_id':channel_id}, store)
        self.api = api
        self.last_photo = {}

    def build_embed(self,payload,key):
        return printer_embed(payload,key)

    def mapped_user(self, payload):
        return user_mapping.discord_id(payload.get('username'))

    def message_content(self, payload, key):
        mapped = self.mapped_user(payload)
        return f'<@{mapped}>' if mapped else None

    def allowed_mentions(self, payload, key):
        mapped = self.mapped_user(payload)
        if not mapped:
            return discord.AllowedMentions.none()
        return discord.AllowedMentions(everyone=False, roles=False,
                                       users=[discord.Object(id=mapped)], replied_user=False)

    async def deliver(self, key, record):
        record = copy.deepcopy(record)
        payload = record['payload']
        pid = payload.get('printer_id')
        now = time.time()
        if payload['event'] in PHOTO_EVENTS and record['state'] == 'pending':
            archived = None
            if payload['event'] in ('print_complete','print_cancelled','print_failed'):
                try:
                    archived = await self.api.finish_photo(payload)
                except Exception:
                    pass
            fresh = 0 <= now-(epoch(payload.get('timestamp')) or 0) < 120
            if archived:
                payload['image'] = base64.b64encode(archived).decode()
                payload['photo_note'] = 'Zdjęcie archiwalne'
            elif fresh and now-self.last_photo.get(pid,0) >= 30:
                self.last_photo[pid] = now
                try:
                    data = await self.api.snapshot(pid)
                    payload['image'] = base64.b64encode(data).decode()
                    payload['photo_note'] = 'Zdjęcie bieżące'
                except Exception as exc:
                    log.warning('Notifier snapshot unavailable: printer=%s error=%s',pid,type(exc).__name__)
                    payload['photo_note'] = 'Bez zdjęcia'
            else:
                payload['photo_note'] = 'Bez zdjęcia'
        await super().deliver(key, record)


class IndependentNotifier:
    def __init__(self, bot, channel_id):
        self.bot = bot
        self.store = Store()
        self.engine = Engine(ReadAPI(bot.bambuddy),self.store)
        self.delivery = Delivery(bot,channel_id,self.store,self.engine.api)
        self.task = None

    async def run(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                await self.engine.poll()
            except Exception as exc:
                self.engine.last_error = type(exc).__name__
                log.warning('Independent notifier polling failed: %s',type(exc).__name__)
            await asyncio.sleep(15)

    def start(self):
        self.task = asyncio.create_task(self.run())
        self.delivery.worker = asyncio.create_task(self.delivery.pump())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        await self.delivery.close()

    def diagnostic(self):
        e = discord.Embed(title='Powiadomienia drukarek — niezależny monitor API',color=0x5865F2)
        e.description = 'REST co 15 s + historia wydruków. Bez webhooka i bez zarządzania AMS.'
        e.add_field(name='Ostatni pełny odczyt',value=f'<t:{int(self.engine.last_ok)}:R>' if self.engine.last_ok else 'Jeszcze nie potwierdzono')
        e.add_field(name='Drukarki',value=str(len(self.store.state['printers'])))
        e.add_field(name='Do wysłania',value=str(sum(r['state']!='sent' for r in self.store.data.values())))
        e.add_field(name='Wysłane (do 7 dni)',value=str(sum(r['state']=='sent' for r in self.store.data.values())))
        if self.engine.last_error:
            e.add_field(name='Odczyt wymaga sprawdzenia',value=safe(self.engine.last_error,200),inline=False)
        e.set_footer(text='Gotowość monitora nie zastępuje testu prawdziwego zdarzenia.')
        return e

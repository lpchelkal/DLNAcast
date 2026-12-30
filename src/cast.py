import logging
from http.client import HTTPException
import sys, secrets, threading, time, re, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET

from connection import discover, service, http

def action(name,**args):
    fields=''.join(f'<{k}>{escape(v)}</{k}>' for k,v in args.items())
    body=f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{name} xmlns:u="{service}"><InstanceID>0</InstanceID>{fields}</u:{name}></s:Body></s:Envelope>'
    req=Request(control_url,body.encode(),{'Content-Type':'text/xml; charset="utf-8"','SOAPAction':f'"{service}#{name}"'})
    with http.open(req,timeout=8) as r: return ET.fromstring(r.read())

FEATURES = 'DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000'

def duration_attribute(video):
    probe = subprocess.run([tracks.FF, '-nostdin', '-hide_banner', '-protocol_whitelist',
                            'file', '-i', video], stderr=subprocess.PIPE, text=True, errors='replace')
    match = re.search(r'Duration: (\d+:\d+:\d+(?:\.\d+)?)', probe.stderr)
    return f' duration="{match[1]}"' if match else ''

def seek_to(value):
    if not re.fullmatch(r'(?:\d+:)?\d+:[0-5]\d', value):
        raise ValueError('Введи время в формате 12:30 или 1:02:30')
    seconds = 0
    for part in value.split(':'):
        seconds = seconds * 60 + int(part)
    target = f'{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}'
    if action('GetPositionInfo').findtext('.//TrackURI') != url:
        raise ValueError('Телевизор не подтвердил адрес видео')
    action('Seek', Unit='REL_TIME', Target=target)
    print('Запрошен переход на', target, flush=True)

class Stream(BaseHTTPRequestHandler):
    def do_HEAD(self): self.send(False)
    def do_GET(self): self.send(True)
    def send(self,body):
        if self.client_address[0]!=tv or self.path!=path: return self.send_error(404)
        start,end=0,size-1
        rng=self.headers.get('Range')
        if rng:
            m=re.fullmatch(r'bytes=(\d*)-(\d*)',rng)
            if not m or not any(m.groups()): return self.send_error(416)
            if m[1]:
                start=int(m[1])
                if m[2]: end=min(end,int(m[2]))
            else: start=max(0,size-int(m[2]))
            if start>end: return self.send_error(416)
        self.send_response(206 if rng else 200)
        if rng: self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        self.send_header('Content-Type',mime)
        self.send_header('Accept-Ranges','bytes')
        self.send_header('transferMode.dlna.org','Streaming')
        self.send_header('contentFeatures.dlna.org', FEATURES)
        self.send_header('Content-Length',str(end-start+1))
        self.end_headers()
        if body:
            logging.info('GET bytes %d-%d', start, end)
            with file.open('rb') as f:
                f.seek(start)
                try:
                    while start<=end:
                        data=f.read(min(262144,end-start+1))
                        if not data: break
                        self.wfile.write(data)
                        start+=len(data)
                except ConnectionError:
                    logging.info('TV closed video connection at byte %d', start)
                else:
                    logging.info('Range completed at byte %d of %d', start, size)

import tempfile, atexit, tracks, select
workspace = tempfile.TemporaryDirectory(prefix="DLNAcast-")
atexit.register(workspace.cleanup)
file=Path(sys.argv[1]).resolve()
ext=file.suffix.lower()
mime={'.mp4':'video/mp4','.m4v':'video/mp4','.mkv':'video/x-matroska','.avi':'video/x-msvideo','.mov':'video/quicktime','.ts':'video/mp2t','.mpg':'video/mpeg'}.get(ext)
if not mime or not file.is_file(): raise SystemExit('Выбери видео, например MP4 или MKV.')
file=tracks.prepare(file, workspace.name)
if file.parent == Path(workspace.name):
    ext=file.suffix
    mime="video/mp4" if ext==".mp4" else "video/x-matroska"
size=file.stat().st_size
ip,tv,control_url=discover()
print("Телевизор:",tv,flush=True)
path='/'+secrets.token_hex(18)+ext
server=ThreadingHTTPServer((ip,0),Stream)
url=f'http://{ip}:{server.server_port}{path}'
meta=f'<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"><item id="1" parentID="0" restricted="1"><dc:title>MacBook</dc:title><upnp:class>object.item.videoItem</upnp:class><res protocolInfo="http-get:*:{mime}:{FEATURES}"{duration_attribute(file)} size="{size}">{url}</res></item></DIDL-Lite>'
log_dir = Path(__file__).resolve().parents[1] / 'logs'
log_dir.mkdir(exist_ok=True)
logging.basicConfig(filename=log_dir / 'playback.log', filemode='w',
                    format='%(asctime)s %(message)s', level=logging.INFO)
logging.info('Session started')
threading.Thread(target=server.serve_forever,daemon=True).start()
action('SetAVTransportURI',CurrentURI=url,CurrentURIMetaData=meta)
action('Play',Speed='1')
print('Управляй пультом телевизора. Оставь окно открытым. Для остановки нажми Ctrl+C.',flush=True)
interactive = sys.stdin.isatty()
if interactive:
    print('Для перемотки введи время, например 12:30, и нажми Enter.', flush=True)
try:
    previous = None
    failures = stopped = 0
    for n in range(7200):
        if interactive:
            if select.select([sys.stdin], [], [], 3)[0]:
                line = sys.stdin.readline()
                if not line:
                    interactive = False
                else:
                    try:
                        seek_to(line.strip())
                    except (ValueError, OSError, ET.ParseError) as error:
                        print('Не удалось перемотать:', error, flush=True)
        else:
            time.sleep(3)
        try:
            state = action('GetTransportInfo').findtext('.//CurrentTransportState')
            if not state:
                raise ValueError('Missing state')
        except (OSError, HTTPException, ET.ParseError, ValueError) as error:
            failures += 1
            stopped = 0
            logging.warning('Status failed: %s (%d)', type(error).__name__, failures)
            if failures == 1:
                print('Телевизор не ответил. Продолжаю передачу и повторяю запрос.', flush=True)
            if failures >= 12:
                raise SystemExit('Телевизор не ответил на 12 запросов подряд.')
            continue
        if failures or state != previous:
            logging.info('TV state: %s', state)
            print(state, flush=True)
        previous, failures = state, 0
        stopped = stopped + 1 if state in ('STOPPED','NO_MEDIA_PRESENT') else 0
        if n >= 2 and stopped >= 2:
            break
except KeyboardInterrupt:
    logging.info('Keyboard interrupt')
    if action('GetPositionInfo').findtext('.//TrackURI')==url: action('Stop')
finally:
    logging.info('Session ended')
    server.shutdown()

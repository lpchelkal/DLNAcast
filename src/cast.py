from ui.i18n import tr
import logging
import errno
import socket
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from playback import player
from playback import streaming
from playback import history
from media import media_cache
from media import tracks
import tempfile
from functools import partial
import sys, secrets, threading, re, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from paths import PROJECT_ROOT
from urllib.request import Request
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET

from dlna.connection import discover, service, http, NotFound
from ui.dialogs import dialog
from dlna.devices import setup

def send_action(control_url, name,**args):
    fields=''.join(f'<{k}>{escape(v)}</{k}>' for k,v in args.items())
    body=f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{name} xmlns:u="{service}"><InstanceID>0</InstanceID>{fields}</u:{name}></s:Body></s:Envelope>'
    req=Request(control_url,body.encode(),{'Content-Type':'text/xml; charset="utf-8"','SOAPAction':f'"{service}#{name}"'})
    with http.open(req,timeout=8) as r: return ET.fromstring(r.read())

FEATURES = 'DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000'

def media_info(video, details):
    probe = subprocess.run([tracks.FF, '-nostdin', '-hide_banner', '-protocol_whitelist',
                            'file', '-i', video], stderr=subprocess.PIPE, text=True, errors='replace')
    match = re.search(r'Duration: (\d+:\d+:\d+(?:\.\d+)?)', probe.stderr)
    details['duration'] = player.seconds(match[1]) if match else None
    video_line = next((line for line in probe.stderr.splitlines()
                       if 'Video: ' in line and 'attached pic' not in line), '')
    codec = re.search(r'Video: (\w+)', video_line)
    size = re.search(r', (\d+)x(\d+)', video_line)
    details['video'] = tr('Video   ') + ' · '.join(filter(None, [
        codec[1].upper() if codec else '',
        f'{size[1]}×{size[2]}' if size else '',
        'HDR' if re.search('smpte2084|arib-std-b67', video_line) else 'SDR']))
    audio = re.search(r'Audio: (\w+).*?Hz, ([^,\n]+)', probe.stderr)
    details['audio'] = tr('Audio   ') + (' · '.join(filter(None, [
        details.get('track'), audio[1].upper(), audio[2]])) if audio else tr('No audio track'))
    return f' duration="{match[1]}"' if match else ''

class Stream(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        logging.info('HTTP %s', self.command)

    def do_HEAD(self): self.send(False)
    def do_GET(self): self.send(True)
    def send(self,body):
        tv, path, file, size, mime = self.server.media
        if self.client_address[0]!=tv or self.path!=path: return self.send_error(404)
        if self.server.live:
            return self.server.live.serve(self, body)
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

MIMES = {'.mp4':'video/mp4','.m4v':'video/mp4','.mkv':'video/x-matroska','.avi':'video/x-msvideo','.mov':'video/quicktime','.ts':'video/mp2t','.mpg':'video/mpeg'}


def stream(source, workspace, bookmark):
    details = {'file': source.name, 'mode': tr('Direct play'),
               'bookmark': bookmark}
    file = tracks.prepare(source, workspace, details)
    while file is not None:
        try:
            ip, tv, control_url = discover()
            break
        except NotFound as exc:
            choice = dialog('missing', tr('{} Check that the TV is on and connected to the network.', exc))
            if choice == '1':
                continue
            if choice != '2' or not setup():
                return False
            # Re-evaluate the video for the new device without asking for the track again.
            if file != source and file.parent == Path(workspace):
                file.unlink(missing_ok=True)
            details.pop('live', None)
            details['mode'] = tr('Direct play')
            file = tracks.prepare(source, workspace, details)
    else:
        return False
    live = details.get('live')
    if not live:
        details['resume'] = bookmark.ask()
    details['tv'] = tv
    action = partial(send_action, control_url)
    log_dir = PROJECT_ROOT / 'logs'
    log_dir.mkdir(exist_ok=True)
    logging.basicConfig(filename=log_dir / 'playback.log', filemode='w', force=True,
                        format='%(asctime)s %(message)s', level=logging.INFO)
    logging.info('Session started')
    if not live:
        return transmit(file, details, ip, tv, action)
    print(tr('Streaming MPEG-TS. If playback fails, choose “Convert and play”.'))
    try:
        live.start(0)
        result = transmit(file, details, ip, tv, action)
    except player.ERRORS as exc:
        logging.exception('Stream failed')
        raise SystemExit(tr('Could not start streaming ({}). Try “Convert and play”.', exc))
    finally:
        live.stop()
    live.save_complete()
    return result


def release_stale_stream(action, ip):
    """Release only an abandoned local DLNAcast URL, never another active player."""
    try:
        if action('GetTransportInfo').findtext('.//CurrentTransportState') not in player.TRANSITIONS:
            return False
        uri = action('GetPositionInfo').findtext('.//TrackURI') or ''
        old = urlsplit(uri)
        if (old.scheme != 'http' or old.hostname != ip or not old.port or
                not re.fullmatch(r'/[0-9a-f]{36}\.[a-z0-9]+', old.path) or
                Path(old.path).suffix not in MIMES):
            return False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(.5)
            if probe.connect_ex((ip, old.port)) != errno.ECONNREFUSED:
                return False
        if action('GetCurrentTransportActions').findtext('.//Actions', '').strip() != 'Stop':
            return False
        if action('GetPositionInfo').findtext('.//TrackURI') != uri:
            return False
        logging.info('Releasing abandoned DLNAcast stream')
        action('Stop')
        for _ in range(10):
            time.sleep(.2)
            state = action('GetTransportInfo').findtext('.//CurrentTransportState')
            if state in ('STOPPED', 'NO_MEDIA_PRESENT'):
                return True
            if state not in player.TRANSITIONS:
                break
    except player.ERRORS:
        logging.warning('Cannot verify abandoned stream', exc_info=True)
    return False


def transmit(file, details, ip, tv, action):
    live = details.get('live')
    ext = file.suffix.lower()
    mime = 'video/mpeg' if live else MIMES[ext]
    size = file.stat().st_size
    duration = media_info(file, details)
    features = FEATURES
    length = f' size="{size}"'
    if live:
        details['duration'] = live.duration
        features = streaming.FEATURES
        length = ''
        duration = f' duration="{player.clock(live.duration)}"' if live.duration else ''
    path='/'+secrets.token_hex(18)+ext
    server=ThreadingHTTPServer((ip,0),Stream)
    server.live = live
    server.media = (tv, path, file, size, mime)
    url=f'http://{ip}:{server.server_port}{path}'
    meta=f'<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"><item id="1" parentID="0" restricted="1"><dc:title>MacBook</dc:title><upnp:class>object.item.videoItem</upnp:class><res protocolInfo="http-get:*:{mime}:{features}"{duration}{length}>{url}</res></item></DIDL-Lite>'
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        try:
            action('SetAVTransportURI', CurrentURI=url, CurrentURIMetaData=meta)
        except HTTPError as exc:
            logging.warning('SetAVTransportURI rejected: HTTP %s', exc.code)
            if exc.code != 500 or not release_stale_stream(action, ip):
                raise
            action('SetAVTransportURI', CurrentURI=url, CurrentURIMetaData=meta)
        action('Play',Speed='1')
        return player.play(action, url, details)
    finally:
        logging.info('Session ended')
        server.shutdown()
        server.server_close()
        details['bookmark'].save()


def main(source):
    while source:
        if source.suffix.lower() not in MIMES or not source.is_file():
            raise SystemExit(tr('Select a video file, such as MP4 or MKV.'))
        bookmark = history.Bookmark(source)
        with tempfile.TemporaryDirectory(prefix="DLNAcast-") as folder:
            completed = stream(source, folder, bookmark)
        if not completed:
            break
        bookmark.clear()
        source = history.offer_next(source, MIMES)


if __name__ == '__main__':
    if sys.argv[1:] == ['--devices']:
        setup()
        sys.exit(0)
    cleaning = sys.argv[1:] == ['--clean']
    with media_cache.session_lock(cleaning):
        if cleaning:
            media_cache.clean()
        else:
            main(Path(sys.argv[1]).resolve())

"""Experimental DLNA streaming from a growing MPEG-TS file."""
from ui.i18n import tr
import logging
from playback import ts_seek
from media.subtitles import video_args
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ui.progress import render

# LG also blocks AVTransport.Seek from the terminal when OP=00.
# Only next_request() authorizes a change of position.
FEATURES = 'DLNA.ORG_OP=10;DLNA.ORG_CI=1;DLNA.ORG_FLAGS=01700000000000000000000000000000'
LABEL = tr('Stream now (experimental)')


def npt_clock(seconds):
    hours, remainder = divmod(round(seconds * 1000), 3600000)
    minutes, remainder = divmod(remainder, 60000)
    whole, millis = divmod(remainder, 1000)
    return f'{hours}:{minutes:02}:{whole:02}.{millis:03}'


class Live:
    def __init__(self, cfg, ff, source, folder, filters, enc, audio, duration, cache, key, current_key, *, seek_audio=None, subtitle=None):
        self.ff, self.source, self.filters = ff, source, filters
        self.subtitle = subtitle
        self.path = Path(folder) / 'live.ts'
        self.enc, self.audio = enc, audio
        self.seek_audio = seek_audio if seek_audio is not None else audio
        self.duration = int(duration) if duration else None
        self.cache, self.key, self.current_key = cache, key, current_key
        try:
            self.buffer = cfg.getint('streaming', 'buffer_seconds', fallback=30)
            self.minimum = cfg.getint('streaming', 'min_buffer_seconds', fallback=10)
            self.save = cache.enabled and cfg.getboolean('streaming', 'save_to_cache', fallback=True)
            if not 0 <= self.minimum <= self.buffer or self.buffer < 1:
                raise ValueError(tr('Set 0 ≤ min_buffer_seconds ≤ buffer_seconds and buffer_seconds ≥ 1'))
        except ValueError as exc:
            raise SystemExit(tr('Check [streaming] — {}', exc))
        self.closed = threading.Event()
        self.process = None
        self.offset = 0
        self.switch_lock = threading.Lock()
        self.switching = False

    def _read_progress(self, proc):
        for line in proc.stdout:
            key, _, value = line.strip().partition('=')
            if key == 'out_time_us' and value.isdigit():
                self.position = max(self.position, int(value) / 1e6)
            elif key == 'speed' and value.endswith('x'):
                self.speed = value
        self.status = proc.wait()
        if not self.closed.is_set():
            logging.info('Streaming encoder exited: %d', self.status)

    def start(self, offset, *, reposition=False):
        self.index = ts_seek.Index()
        self.reconnect = ts_seek.Reconnect(offset)
        self.offset = offset
        self.path.unlink(missing_ok=True)
        remaining = max(0, (self.duration or 0) - offset)
        if remaining * (self.enc.bitrate + 256000) * 1.08 / 8 > shutil.disk_usage(self.path.parent).free:
            raise SystemExit(tr('Not enough disk space for the temporary MPEG-TS file.'))
        for hardware in ([True, False] if self.enc.hardware else [False]):
            self.position, self.speed, self.status = 0, '—', None
            self.closed = threading.Event()
            args = self.enc.arguments(hardware)
            if '-tag:v' in args:  # hvc1 is an MP4 tag
                args = args[:args.index('-tag:v')]
            cmd = [self.ff, '-y', '-nostdin', '-loglevel', 'error', '-nostats',
                   '-progress', 'pipe:1', '-protocol_whitelist', 'file',
                   '-ss', str(offset), '-i', self.source, *video_args(self.filters, self.subtitle, offset, pixel=self.enc.pixel),
                   *(self.seek_audio if offset else self.audio), *args, '-g', '48', '-flush_packets', '1',
                   '-mpegts_start_pid', '256', '-output_ts_offset', str(offset), '-muxdelay', '0', '-f', 'mpegts', self.path]
            logging.info('Start MPEG-TS at %ds, hardware=%s', offset, hardware)
            self.process = subprocess.Popen(cmd, cwd=self.path.parent, stdout=subprocess.PIPE, text=True)
            self.reader = threading.Thread(target=self._read_progress, args=(self.process,), daemon=True)
            self.reader.start()
            start = time.monotonic()
            while self.status is None:
                # On a terminal seek the TV is already waiting for HTTP data.
                if (self.position > 0 if reposition else self.position >= self.buffer) and self.path.is_file() and self.path.stat().st_size:
                    break
                if reposition:
                    if time.monotonic() - start > 8:
                        break
                    time.sleep(.05)
                    continue
                print('\r\033[2K' + render(self.position, self.buffer, time.monotonic()-start,
                      stage=tr('Buffering')), end='', flush=True)
                time.sleep(.25)
            if self.status in (None, 0) and self.path.is_file() and self.path.stat().st_size:
                if reposition:
                    logging.info('Seek ready in %.2fs', time.monotonic() - start)
                    return
                print('\r\033[2K' + render(self.buffer, self.buffer, 0, True, tr('Buffering')), flush=True)
                return
            self._stop_encoder()
            if hardware and not reposition:
                print(tr('Retrying with the software encoder.'))
        raise SystemExit(tr('Could not prepare the stream. Choose “Convert and play”.'))

    def stop(self):
        with self.switch_lock:
            self._stop_encoder()

    def _stop_encoder(self):
        self.closed.set()
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=.5 if self.switching else 4)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.reader.join()
        self.process.stdout.close()
        self.process = None

    def save_complete(self):
        if not self.save or self.offset or self.status != 0:
            return
        if self.duration and self.position + 3 < self.duration:
            return
        def remux(target):
            subprocess.run([self.ff, '-nostdin', '-loglevel', 'error', '-i', self.path,
                            '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy', target], check=True)
        try:
            print(tr('Saving the completed video to the cache…'), flush=True)
            self.cache.prepare(self.key, self.path.stat().st_size, remux, self.current_key)
        except (OSError, SystemExit, subprocess.CalledProcessError) as exc:
            print(tr('Could not cache the video — {}', exc))

    def _reposition(self, target):
        logging.info('Terminal seek outside buffer: %ds -> %ds', self.offset, target)
        self.switching = True
        try:
            self._stop_encoder()
            self.start(target, reposition=True)
        except (OSError, SystemExit) as exc:
            self._stop_encoder()
            self.status = -1
            raise RuntimeError(str(exc)) from exc
        finally:
            self.switching = False

    def serve(self, handler, body):
        rng = handler.headers.get('Range')
        seek = handler.headers.get('TimeSeekRange.dlna.org')
        logging.info('MPEG-TS %s range=%s npt=%s', handler.command, rng, seek)
        handler.close_connection = True
        try:
            with self.switch_lock:
                if self.closed.is_set():
                    return
                target, local = self.reconnect.next_request(seek) if body else (self.offset, False)
                if local and (target < self.offset or target >= self.offset + self.position):
                    try:
                        self._reposition(target)
                    except RuntimeError as exc:
                        logging.error('Terminal seek failed: %s', exc)
                        return handler.send_error(503)
                closed, timeline, index = self.closed, self.reconnect, self.index
                offset = self.offset
                stream_file = self.path.open('rb')
            with stream_file as f:
                # The renderer may send NPT, Range or a plain GET for the same
                # UPnP command. Never use those headers as a seek instruction.
                relative, start = index.lookup(f, max(0, target - offset))
                if closed.is_set():
                    return
                stamp = offset + relative
                logging.info('MPEG-TS local=%s target=%s stamp=%.3f byte=%d',
                             local, target, stamp, start)
                # webOS sends both Range and NPT. Return the actual keyframe
                # range, never the TV's estimated byte position in a VBR stream.
                partial = bool(rng and seek)
                handler.send_response(206 if partial else 200)
                if partial:
                    # Growing streams have no final size. webOS needs the
                    # current span with an unknown total and an open connection.
                    complete = self.status == 0
                    size = f.seek(0, 2)
                    handler.send_header('Content-Range', f'bytes {start}-{size-1}/{size if complete else "*"}')
                    if complete:
                        handler.send_header('Content-Length', str(size-start))
                handler.send_header('Content-Type', 'video/mpeg')
                handler.send_header('Connection', 'close')
                handler.send_header('Accept-Ranges', 'none')
                handler.send_header('transferMode.dlna.org', 'Streaming')
                handler.send_header('contentFeatures.dlna.org', FEATURES)
                total = npt_clock(self.duration) if self.duration else '*'
                finish = total if self.duration else ''
                available = self.duration if self.status == 0 and self.duration else offset + self.position
                handler.send_header('availableSeekRange.dlna.org', f'1 npt=0:00:00.000-{npt_clock(available)}')
                handler.send_header('TimeSeekRange.dlna.org', f'npt={npt_clock(stamp)}-{finish}/{total}')
                handler.end_headers()
                if not body:
                    return
                f.seek(start)
                anchored = False
                while not closed.is_set():
                    done = self.status is not None
                    chunk = f.read(188 * 512)
                    if chunk:
                        handler.wfile.write(chunk)
                        if not anchored:
                            blocked = not local and bool(seek or (rng and rng != 'bytes=0-'))
                            timeline.anchor_at(stamp, blocked=blocked)
                            anchored = True
                    elif done:
                        break
                    else:
                        closed.wait(.1)
        except (ConnectionError, FileNotFoundError):
            logging.info('MPEG-TS client disconnected')

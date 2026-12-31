"""Index random access packets written by the FFmpeg MPEG-TS muxer."""
import bisect
import mmap
import re
import threading
import time
import logging

PACKET = 188
# First mapped stream is video, PID 0x100. PUSI + adaptation field with random access flag.
KEY = re.compile(rb'\x47\x41\x00[\x30-\x3f].[\x40-\x7f\xc0-\xff]', re.S)
PAT = b'\x47\x40\x00'


class Index:
    def __init__(self):
        self.lock = threading.Lock()
        self.times = []
        self.offsets = []
        self.scanned = 0

    def lookup(self, file, target):
        if not target:
            return 0, 0
        with self.lock:
            if not self.times or self.times[-1] < target:
                self.extend(file, target)
            i = bisect.bisect_right(self.times, target) - 1
            return (self.times[i], self.offsets[i]) if i >= 0 else (0, 0)

    def extend(self, file, target):
        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            end = len(data) // PACKET * PACKET
            for match in KEY.finditer(data, self.scanned, end):
                start = match.start()
                if start % PACKET:
                    continue
                pes = start + 5 + data[start + 4]
                if pes + 14 > start + PACKET or data[pes:pes+3] != b'\x00\x00\x01':
                    continue
                if not data[pes+7] & 128:
                    continue
                a,b,c,d,e = data[pes+9:pes+14]
                pts = ((a & 14)<<29) | (b<<22) | ((c & 254)<<14) | (d<<7) | (e>>1)
                if not self.times:
                    self.origin = pts
                stamp = ((pts - self.origin) % (1 << 33)) / 90000
                # Include the PAT and PMT immediately preceding the keyframe.
                pat = data.rfind(PAT, max(0, start - 256*PACKET), start)
                while pat >= 0 and pat % PACKET:
                    pat = data.rfind(PAT, max(0, start - 256*PACKET), pat)
                if pat < 0:
                    continue
                self.times.append(stamp)
                self.offsets.append(pat if stamp else 0)
                if stamp >= target:
                    self.scanned = start + PACKET
                    return
            self.scanned = end


def matches_time(header, target):
    value = header.partition('=')[2].partition('-')[0]
    parts = value.split(':')
    if not 1 <= len(parts) <= 3:
        return False
    try:
        seconds = sum(float(part) * 60**i for i, part in enumerate(reversed(parts)))
    except ValueError:
        return False
    # webOS rounds an AVTransport seek to a nearby keyframe (e.g. 17 -> 18).
    return abs(seconds - target) <= 2


class Reconnect:
    """Track the original stream timeline when a renderer reopens the URL."""
    def __init__(self, offset=0):
        self.offset = offset
        self.lock = threading.Lock()
        self.pending = None
        self.restore = None
        self.last = offset
        self.sample_time = time.monotonic()
        self.base = offset
        self.anchor = None
        if offset:
            self.anchor_at(offset)

    def request(self, target):
        with self.lock:
            self.restore = None
            self.pending = (target, time.monotonic() + 8)

    def cancel(self):
        with self.lock:
            self.pending = None

    def next_request(self, seek=None):
        """A renderer GET may consume only a matching terminal command."""
        with self.lock:
            if self.pending and time.monotonic() > self.pending[1]:
                self.pending = None
            if self.pending:
                target = self.pending[0]
                logging.info('Pending terminal seek: target=%s npt=%s', target, seek)
                if not seek or matches_time(seek, target):
                    self.pending = None
                    return target, True
            return max(self.offset, self.last), False

    def anchor_at(self, stamp, blocked=False):
        with self.lock:
            self.anchor = round(stamp)
            self.deadline = time.monotonic() + 4
            if blocked and not self.pending:
                self.restore = self.last

    def correction(self, raw):
        """Restore the TV clock once if a remote seek reset its counter."""
        with self.lock:
            target, self.restore = self.restore, None
            if target is None or self.pending or (raw is not None and abs(raw - target) <= 3):
                return None
            self.pending = (target, time.monotonic() + 6)
            return target

    def position(self, raw, paused=False):
        if raw is None:
            return None
        with self.lock:
            now = time.monotonic()
            if self.anchor is not None:
                if self.last and paused and abs(raw + self.base - self.last) <= 2:
                    return self.last
                if raw <= 2 and self.anchor > 2:
                    self.base = self.anchor
                elif abs(raw - self.anchor) <= 4:
                    self.base = 0
                elif self.offset and abs(raw + self.offset - self.anchor) <= 3:
                    self.base = self.offset
                else:
                    if now < self.deadline:
                        return self.last
                    logging.warning('Ignoring unconfirmed TV position: %s', raw)
                    self.anchor = None
                    return self.last
                logging.info('TV timeline: raw=%s anchor=%s correction=%s', raw, self.anchor, self.base)
                self.anchor = None
            else:
                # LG can report zero briefly, then resume absolute film time.
                # Never let an unsolicited clock jump become a new bookmark.
                tolerance = max(5, now - self.sample_time + 3)
                if abs(raw + self.base - self.last) > tolerance:
                    if abs(raw - self.last) <= tolerance:
                        self.base = 0
                    else:
                        self.sample_time = now
                        return self.last
            self.sample_time = now
            self.last = max(self.offset, raw + self.base)
            return self.last

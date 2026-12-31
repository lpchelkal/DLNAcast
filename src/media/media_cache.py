"""Готовые копии для отложенного просмотра."""
from ui.i18n import tr
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
from paths import PROJECT_ROOT
import re
import shutil
import tempfile
import time

ROOT = PROJECT_ROOT / 'data' / 'cache'


def quantity(value, units):
    match = re.fullmatch(r'([1-9]\d*)\s*([a-z]+)', value.lower())
    if not match or match[2] not in units:
        raise ValueError(tr('Invalid value {}. Available units: {}', value, ', '.join(units)))
    return int(match[1]) * units[match[2]]


def cache_key(source, track, filters, enc, sound):
    stat = source.stat()
    key = (1, str(source.resolve()), stat.st_size, stat.st_mtime_ns,
           track, filters, enc, sound)
    return hashlib.sha256(repr(key).encode()).hexdigest()


class Cache:
    def __init__(self, cfg):
        self.root = ROOT
        try:
            self.enabled = cfg.getboolean('cache', 'enabled', fallback=True)
            self.limit = quantity(cfg.get('cache', 'max_size', fallback='20GB'),
                                  {'mb': 10**6, 'gb': 10**9})
            self.ttl = quantity(cfg.get('cache', 'ttl', fallback='48h'),
                                {'m': 60, 'h': 3600, 'd': 86400})
        except ValueError as exc:
            raise SystemExit(tr('Check [cache] in config.ini — {}', exc))
        if self.enabled and self.root.exists():
            self.prune()

    def prune(self, reserve=0):
        cutoff = time.time() - self.ttl
        files = []
        for path in self.root.glob('*.mp4'):
            if not re.fullmatch('[a-f0-9]{64}', path.stem) or path.is_symlink():
                continue
            stat = path.stat()
            if stat.st_mtime <= cutoff or not stat.st_size:
                path.unlink(missing_ok=True)
            else:
                files.append((stat.st_mtime, path, stat.st_size))
        total = sum(size for _, _, size in files) + reserve
        for _, path, size in sorted(files):
            if total <= self.limit:
                break
            path.unlink(missing_ok=True)
            total -= size

    def find(self, key):
        path = self.root / (key + '.mp4')
        if self.enabled and not path.is_symlink() and path.is_file():
            return path

    def prepare(self, key, estimate, encode, current_key):
        self.root.mkdir(parents=True, exist_ok=True)
        if estimate > self.limit:
            raise SystemExit(tr('The estimated file size exceeds max_size in [cache].'))
        if estimate > shutil.disk_usage(self.root).free:
            raise SystemExit(tr('Not enough free space to prepare the video.'))
        with tempfile.TemporaryDirectory(dir=self.root, prefix='partial-') as folder:
            temp = Path(folder) / 'film.mp4'
            encode(temp)
            size = temp.stat().st_size
            if size == 0 or size > self.limit:
                raise SystemExit(tr('The output file is empty or exceeds max_size.'))
            if current_key() != key:
                raise SystemExit(tr('The source file changed during preparation. Please try again.'))
            self.prune(size)
            os.utime(temp, None)
            temp.replace(self.root / (key + '.mp4'))


@contextmanager
def session_lock(cleaning):
    """Просмотры совместимы между собой, очистке нужен исключительный доступ."""
    ROOT.parent.mkdir(parents=True, exist_ok=True)
    with (ROOT.parent / '.session.lock').open('a') as lock:
        mode = fcntl.LOCK_EX if cleaning else fcntl.LOCK_SH
        try:
            fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(tr('DLNAcast is busy. Wait for playback, conversion or cleanup to finish.'))
        yield


def clean():
    """Удалить только файлы, имена которых создаёт DLNAcast."""
    files, folders = [], []
    if not ROOT.is_symlink() and not ROOT.parent.is_symlink() and ROOT.is_dir():
        files.extend(p for p in ROOT.glob('*.mp4') if re.fullmatch('[a-f0-9]{64}', p.stem))
        folders.extend(p for p in ROOT.glob('partial-*')
                       if re.fullmatch(r'partial-[a-z0-9_]{8}', p.name))

    tmp = Path(tempfile.gettempdir())
    folders.extend(p for p in tmp.iterdir()
                   if re.fullmatch(r'(?:DLNAcast|LGCast)-[a-z0-9_]{8}', p.name))
    owned = []
    for folder in folders:
        if folder.is_symlink() or not folder.is_dir() or folder.stat().st_uid != os.getuid():
            continue
        owned.append(folder)
        files.extend(folder / name for name in ('film.mp4', 'film.mkv', 'cached.mp4', 'live.ts'))

    count = size = 0
    for path in files:
        if path.is_symlink() or not path.is_file():
            continue
        stat = path.stat()
        if stat.st_uid != os.getuid():
            continue
        path.unlink()
        count += 1
        if stat.st_nlink == 1:
            size += stat.st_size
    for folder in owned:
        if not any(folder.iterdir()):
            folder.rmdir()
    print(tr('Files removed: {}. Space freed: {:.2f} MB.', count, size / 1000000))

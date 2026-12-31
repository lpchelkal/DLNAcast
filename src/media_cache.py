"""Готовые копии для отложенного просмотра."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1] / 'data' / 'cache'


def quantity(value, units):
    match = re.fullmatch(r'([1-9]\d*)\s*([a-z]+)', value.lower())
    if not match or match[2] not in units:
        raise ValueError(f'Некорректное значение {value}. Единицы: {", ".join(units)}')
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
            raise SystemExit(f'Проверь [cache] в config.ini — {exc}')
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
            raise SystemExit('Ожидаемый размер копии превышает max_size в разделе [cache].')
        if estimate > shutil.disk_usage(self.root).free:
            raise SystemExit('Недостаточно места для подготовки видео.')
        with tempfile.TemporaryDirectory(dir=self.root, prefix='partial-') as folder:
            temp = Path(folder) / 'film.mp4'
            encode(temp)
            size = temp.stat().st_size
            if size == 0 or size > self.limit:
                raise SystemExit('Копия пуста или превышает ограничение max_size.')
            if current_key() != key:
                raise SystemExit('Исходный файл изменился во время подготовки. Повторите запуск.')
            self.prune(size)
            os.utime(temp, None)
            temp.replace(self.root / (key + '.mp4'))

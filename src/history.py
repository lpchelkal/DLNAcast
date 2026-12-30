"""Локальные отметки просмотра."""
import hashlib
import logging
from pathlib import Path
import subprocess
import tempfile
import time

DIRECTORY = Path(__file__).resolve().parents[1] / 'data' / 'history'
DIALOG = """on run argv
    try
        if (item 1 of argv) is "resume" then
            set promptText to "Продолжить просмотр с " & (item 2 of argv) & "?" & return & return & (item 3 of argv)
            set answer to display dialog promptText with title "DLNAcast" buttons {"Отмена", "С начала", "Продолжить"} default button 3 cancel button 1
            return button returned of answer
        end if
    on error number -128
        return 0
    end try
end run"""


def dialog(*args):
    return subprocess.check_output(['/usr/bin/osascript', '-e', DIALOG, *args], text=True).strip()


class Bookmark:
    def __init__(self, source, directory=DIRECTORY):
        stat = source.stat()
        key = f'{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}'
        self.path = directory / hashlib.sha256(key.encode()).hexdigest()
        self.source = source
        self.last = self.total = None
        self.previous_state = None
        self.written = None
        self.saved = self.updated = 0

    def ask(self):
        try:
            pos = int(self.path.read_text())
        except (OSError, ValueError):
            return 0
        if pos < 1:
            return 0
        stamp = f'{pos//3600:02}:{pos//60%60:02}:{pos%60:02}'
        choice = dialog('resume', stamp, self.source.name)
        if choice == 'Продолжить':
            return pos
        if choice == 'С начала':
            return 0
        raise SystemExit(0)

    def update(self, pos, total, state):
        if pos is None or pos < 1 or (total and pos > total + 1):
            return
        self.last, self.total, self.previous_state = pos, total, state
        self.updated = time.monotonic()
        if self.updated - self.saved >= 5 or state == 'PAUSED_PLAYBACK':
            self.save()

    def save(self):
        if self.last is None or self.written == self.last:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, mode='w', delete=False) as f:
                f.write(str(self.last))
            Path(f.name).replace(self.path)
            self.written = self.last
            self.saved = time.monotonic()
        except OSError as exc:
            logging.warning('Cannot save position: %s', exc)

    def finished(self):
        # После окончания LG сбрасывает RelTime в 0 и не сообщает причину остановки.
        return bool(self.total and self.previous_state == 'PLAYING'
                    and time.monotonic() - self.updated < 12
                    and self.total - self.last <= min(5, max(1, self.total // 20)))

    def clear(self):
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            logging.warning('Cannot clear position: %s', exc)

"""Локальные отметки просмотра и переход между сериями."""
import hashlib
import logging
from pathlib import Path
import re
import subprocess
import tempfile
import time

DIRECTORY = Path(__file__).resolve().parents[1] / 'data' / 'history'
EPISODE = re.compile(r'(?i)(.*?)(?:s(\d{1,3})[ ._-]*e|(\d{1,3})x)(\d{1,4})(?!\d)')


def episode(path):
    match = EPISODE.match(path.stem)
    if not match:
        return None
    title = re.sub(r'[ ._-]+', ' ', match[1]).strip().casefold()
    return title, int(match[2] or match[3]), int(match[4])


def following(source, extensions):
    current = episode(source)
    if not current:
        return []
    title, season, number = current
    return sorted(p for p in source.parent.iterdir()
                  if p.suffix.lower() in extensions and not p.name.startswith('.')
                  and episode(p) == (title, season, number + 1)
                  and p.is_file() and not p.is_symlink())


DIALOG = """on run argv
    try
        if (item 1 of argv) is "resume" then
            set promptText to "Продолжить просмотр с " & (item 2 of argv) & "?" & return & return & (item 3 of argv)
            set answer to display dialog promptText with title "DLNAcast" buttons {"Отмена", "С начала", "Продолжить"} default button 3 cancel button 1
            return button returned of answer
        end if
        set optionsList to items 2 thru -1 of argv
        if (count of optionsList) is 1 then
            set promptText to "Смотреть следующую серию?" & return & return & (item 1 of optionsList)
            display dialog promptText with title "DLNAcast" buttons {"Завершить", "Смотреть"} default button 2 cancel button 1
            return 1
        end if
        set picked to choose from list optionsList with title "DLNAcast" with prompt "Выберите файл следующей серии" OK button name "Смотреть" cancel button name "Завершить"
        if picked is false then return 0
        repeat with n from 1 to count of optionsList
            if (item n of optionsList) is (item 1 of picked) then return n
        end repeat
    on error number -128
        return 0
    end try
end run"""


def dialog(*args):
    return subprocess.check_output(['/usr/bin/osascript', '-e', DIALOG, *args], text=True).strip()


def offer_next(source, extensions):
    files = following(source, extensions)
    if files:
        choice = int(dialog('next', *(p.name for p in files)))
        if 1 <= choice <= len(files):
            return files[choice - 1]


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

"""Однострочный индикатор подготовки файла по данным FFmpeg."""
from ui.i18n import tr
import re
import shutil
import subprocess
import sys
import time


def duration_seconds(info):
    match = re.search(r'Duration: (\d+):(\d+):(\d+(?:\.\d+)?)', info)
    if match:
        hours, minutes, seconds = match.groups()
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return None


def render(position, duration, elapsed, done=False, stage=""):
    width = max(1, shutil.get_terminal_size().columns - 1)
    prefix = stage + '  ' if stage and width >= len(stage) + 35 else ''
    width -= len(prefix)
    if not duration:
        label = tr('Done') if done else tr('Processed {}:{:02d}', int(position) // 60, int(position) % 60)
        length = min(32, width - len(label) - 4)
        if length < 5:
            return prefix + label[:width]
        offset = int(elapsed * 4) % (length - 2)
        bar = '█' * length if done else '░' * offset + '███' + '░' * (length - offset - 3)
        return f'{prefix}[{bar}]  {label}'
    percent = 100 if done else min(99, int(100 * position / duration))
    label = f'{percent:3d}%'
    if done:
        label += tr('  Done')
    elif 0 < position < duration and elapsed >= 2:
        left = round(elapsed * (duration - position) / position)
        label += tr('  Remaining ≈ {}:{:02d}', left // 60, left % 60)
    length = min(32, width - len(label) - 4)
    if length < 5:
        return label[:width]
    filled = length * percent // 100
    return prefix + '[' + '█' * filled + '░' * (length - filled) + ']  ' + label


def run_ffmpeg(cmd, duration, stage="", *, cwd=None):
    interactive = sys.stdout.isatty()
    start = time.monotonic()
    position = 0.0

    def update(done=False):
        line = render(position, duration, time.monotonic() - start, done, stage)
        print('\r\033[2K' + line, end='', flush=True)

    # FFmpeg пишет прогресс в stdout, а ошибки по-прежнему выводит в stderr.
    with subprocess.Popen([cmd[0], '-nostats', '-progress', 'pipe:1', *cmd[1:]],
                          cwd=cwd, stdout=subprocess.PIPE, text=True, errors='replace') as proc:
        try:
            if interactive:
                update()
            for line in proc.stdout:
                key, _, value = line.strip().partition('=')
                if key == 'out_time_us' and (value.isdigit() or not duration):
                    if value.isdigit():
                        position = max(position, int(value) / 1_000_000)
                    if interactive:
                        update()
            status = proc.wait()
            if status == 0:
                if interactive:
                    update(done=True)
                else:
                    print(tr('Preparation complete.'), flush=True)
            return status
        except KeyboardInterrupt:
            proc.terminate()
            raise
        finally:
            if interactive:
                print(flush=True)

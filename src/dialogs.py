"""Native macOS dialogs shared by playback and media preparation."""
from pathlib import Path
import subprocess


def dialog(mode, prompt, *items):
    script = Path(__file__).with_name('dialog.js')
    return subprocess.check_output(
        ['/usr/bin/osascript', '-l', 'JavaScript', script, mode, prompt, *items],
        text=True,
    ).strip()

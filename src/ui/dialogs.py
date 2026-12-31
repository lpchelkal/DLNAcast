"""Native macOS dialogs shared by playback and media preparation."""
from pathlib import Path
import subprocess
import json
from ui.i18n import tr


def buttons(mode):
    cancel = tr('Cancel')
    return {
        'language': ['OK', 'Cancel / Отмена'],
        'devices': [tr('Select'), cancel],
        'profile': [tr('Apply'), tr('Edit manually'), cancel],
        'retry': [tr('Retry'), cancel],
        'missing': [tr('Retry'), tr('Find another TV'), cancel],
        'resume': [tr('Resume'), tr('Start over'), cancel],
        'next': [tr('Play'), tr('Finish')],
    }.get(mode, [tr('Next'), cancel])


def dialog(mode, prompt, *items):
    script = Path(__file__).with_name('dialog.js')
    return subprocess.check_output(
        ['/usr/bin/osascript', '-l', 'JavaScript', script, mode, json.dumps(buttons(mode)), prompt, *items],
        text=True,
    ).strip()

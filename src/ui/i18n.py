"""Language preference shared by the launcher and playback processes."""
import json
from pathlib import Path
from paths import PROJECT_ROOT
import tempfile

PREFERENCE = PROJECT_ROOT / 'config/language'


def saved_language():
    try:
        value = PREFERENCE.read_text(encoding='utf-8').strip()
    except (FileNotFoundError, UnicodeError):
        return None
    return value if value in ('en', 'ru') else None


def save_language(language):
    if language not in ('en', 'ru'):
        raise ValueError(language)
    PREFERENCE.parent.mkdir(exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=PREFERENCE.parent, delete=False)
    try:
        with tmp:
            tmp.write((language + '\n').encode())
        Path(tmp.name).replace(PREFERENCE)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


LANGUAGE = saved_language()
MESSAGES = (json.loads(Path(__file__).with_name('ru.json').read_text(encoding='utf-8'))
            if LANGUAGE == 'ru' else {})


def tr(message, *args):
    template = MESSAGES.get(message, message)
    return template.format(*args) if args else template

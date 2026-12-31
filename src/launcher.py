"""macOS entry point. Select the language before importing localized modules."""
import os
from pathlib import Path
import subprocess
import sys

from ui.dialogs import dialog
from ui.i18n import LANGUAGE, save_language, tr


def usage(stream):
    print(tr('DLNAcast — stream local video to a TV on your network'), file=stream)
    print(tr('Usage: ./cast.sh [--help | --language | --devices | --update-profiles | --clean]'), file=stream)
    print(file=stream)
    for option, description in [
        (tr('No options'), tr('Choose a video to play.')),
        ('--help', tr('Show this help and exit.')),
        ('--language', tr('Choose English or Russian for the interface.')),
        ('--devices', tr('Find a TV on the local network and configure it.')),
        ('--update-profiles', tr('Update LG and Samsung profiles from GitHub.')),
        ('--clean', tr('Delete all cached and temporary copies without confirmation.')),
        ('', tr('Original files, settings and playback history are preserved.')),
        ('', tr('Cleanup is unavailable during playback or conversion.')),
    ]:
        print(f'{option:18} {description}', file=stream)


def main(args):
    if args == ['--help']:
        usage(sys.stdout)
        return 0
    if args == ['--update-profiles']:
        from dlna.catalog import update
        update()
        return 0
    if args == ['--clean']:
        os.execl(sys.executable, sys.executable, 'src/cast.py', '--clean')
    if args not in ([], ['--language'], ['--devices']):
        usage(sys.stderr)
        return 2
    if not os.access('/usr/bin/osascript', os.X_OK) or (
            not args and not os.access('/usr/bin/caffeinate', os.X_OK)):
        raise SystemExit(tr('Required macOS tools are missing. Check osascript and caffeinate.'))
    if LANGUAGE is None or args == ['--language']:
        languages = [('en', 'English'), ('ru', 'Русский')]
        if LANGUAGE == 'ru':
            languages.reverse()
        choice = int(dialog('language', 'Choose your language / Выберите язык',
                            *(name for _, name in languages)))
        if not choice:
            return 0
        try:
            save_language(languages[choice - 1][0])
        except OSError as exc:
            raise SystemExit(tr('Could not save the language preference: {}', exc)) from None
        if args == ['--language']:
            return 0
        # Reload translated labels before continuing the first run.
        os.execl(sys.executable, sys.executable, __file__, *args)
    if not args:
        from media.ffmpeg import ensure_ffmpeg
        ensure_ffmpeg()
    if args == ['--devices'] or not Path('config/config.ini').is_file():
        from dlna.devices import setup
        if not setup() or args:
            return 0
    script = """on run argv
        return POSIX path of (choose file with prompt (item 1 of argv))
    end run"""
    result = subprocess.run(['/usr/bin/osascript', '-e', script, tr('DLNAcast — Choose a video')],
                            capture_output=True, text=True)
    if result.returncode:
        if '-128' in result.stderr:
            return 0
        raise SystemExit(result.stderr.strip())
    os.execl('/usr/bin/caffeinate', 'caffeinate', '-di', sys.executable,
             'src/cast.py', result.stdout.removesuffix('\n'))


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

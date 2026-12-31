"""Install a local FFmpeg binary without modifying the Python environment."""
from pathlib import Path
import subprocess
import sys
import tempfile

from paths import PROJECT_ROOT
from ui.i18n import tr

DEPS = PROJECT_ROOT / '.deps'
LOCAL = DEPS / 'ffmpeg'


def bundled(folder):
    return next((folder / 'imageio_ffmpeg/binaries').glob('ffmpeg-*'), None)


def executable():
    return LOCAL if LOCAL.is_file() else bundled(DEPS)


def works(binary):
    if not binary:
        return False
    try:
        return subprocess.run([binary, '-version'], timeout=10, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_ffmpeg():
    if works(executable()):
        return
    print(tr('Installing FFmpeg in .deps for DLNAcast…'), flush=True)
    try:
        DEPS.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=DEPS) as folder:
            stage = Path(folder)
            python = sys.executable
            if subprocess.run([python, '-m', 'pip', '--version'], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode:
                # Bootstrap pip only in a disposable environment.
                subprocess.run([python, '-m', 'venv', stage / 'env'], check=True)
                python = stage / 'env/bin/python'
            subprocess.run([python, '-m', 'pip', '--disable-pip-version-check', '--no-input',
                            'install', '--only-binary=:all:', '--no-deps', '--target', stage / 'pkg',
                            'imageio-ffmpeg'], check=True)
            binary = bundled(stage / 'pkg')
            if not works(binary):
                raise SystemExit(tr('The downloaded FFmpeg binary could not run on this Mac.'))
            binary.replace(LOCAL)
    except subprocess.CalledProcessError:
        raise SystemExit(tr('Could not install FFmpeg. Check your internet connection and Python installation (pip or venv), then run ./cast.sh again.')) from None
    except OSError as exc:
        raise SystemExit(tr('Could not set up FFmpeg: {}', exc)) from None

import re
from video import conversion
from progress import duration_seconds, run_ffmpeg
from profile_config import load
import subprocess
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / '.deps/imageio_ffmpeg/binaries'
FF = next(BIN.glob('ffmpeg-*'), None)
LANG = {'rus':'Русский','eng':'Английский','ukr':'Украинский','jpn':'Японский',
        'fra':'Французский','fre':'Французский','spa':'Испанский','deu':'Немецкий',
        'ger':'Немецкий','kor':'Корейский','und':'Язык не указан'}

def inspect_media(source, cfg, enc):
    if not FF:
        raise SystemExit('Не найден FFmpeg в папке DLNAcast/.deps')
    probe = subprocess.run([FF,'-nostdin','-hide_banner','-protocol_whitelist','file',
                            '-i',source,'-map','0:a?','-t','0','-c','copy','-f','null','-'],
                           stderr=subprocess.PIPE, text=True, errors='replace')
    info = probe.stderr.split('Stream mapping:')[0].split('Output #')[0]
    result = {}
    for block in re.split(r'(?m)^\s*Stream #0:',info)[1:]:
        match = re.match(r'(\d+)(?:\[.*?\])?(?:\((.*?)\))?: Audio: ([^,\s]+)(.*)',block)
        if not match:
            continue
        index, lang, codec, details = match.groups()
        title = re.search(r'(?im)^\s*(?:title|handler_name)\s*:\s*(.+)$',block)
        name = title[1].strip() if title else ''
        channels = re.search(r'Hz, ([^,]+)',details)
        parts = [LANG.get(lang or 'und',lang), name if name not in ('SoundHandler','Core Media Audio') else '',
                 codec.upper(), channels[1] if channels else '']
        label = f'{len(result)+1}. ' + ' · '.join(p for p in parts if p)
        result[label] = (index, codec.lower(), channels[1] if channels else '')
    if not result and 'Video:' not in info:
        raise SystemExit('Не удалось прочитать видео. Проверь, что файл скачан полностью.')
    return result, conversion(info, cfg, enc), duration_seconds(info)

def choose(labels):
    script = """on run itemsList
        set optionsList to itemsList as list
        set picked to choose from list optionsList with title "DLNAcast" with prompt "Выбери аудиодорожку" default items {item 1 of optionsList} OK button name "Смотреть" cancel button name "Отмена"
        if picked is false then return 0
        repeat with n from 1 to count of optionsList
            if (item n of optionsList) is (item 1 of picked) then return n
        end repeat
    end run"""
    n = int(subprocess.check_output(['/usr/bin/osascript','-e',script,*labels],text=True))
    if not n:
        raise SystemExit(0)
    return labels[n-1]

DIALOG = """on run argv
    try
        set answer to display dialog (item 1 of argv) with title "DLNAcast" with icon caution buttons {"Отмена", "Без конвертации", "Конвертировать"} default button 3 cancel button 1
        return button returned of answer
    on error number -128
        return "Отмена"
    end try
end run"""


def confirm_conversion(plan):
    choice = subprocess.check_output(
        ['/usr/bin/osascript', '-e', DIALOG, plan.warning], text=True
    ).strip()
    if choice == 'Конвертировать':
        return plan.filters
    if choice == 'Без конвертации':
        return None
    raise SystemExit(0)


def prepare(source, folder, details=None):
    cfg, enc, sound = load()
    options, plan, duration = inspect_media(source, cfg, enc)
    filters = confirm_conversion(plan) if plan else None
    if len(options) < 2 and not filters and 'audio' not in cfg:
        return source
    selected = choose(list(options)) if len(options) > 1 else next(iter(options), None)
    audio = []
    if selected:
        if details is not None:
            details['track'] = selected.split('. ', 1)[-1].rsplit(' · ', 2)[0]
        index, codec, layout = options[selected]
        args = sound.arguments(codec, layout)
        if len(options) == 1 and not filters and args == ['-c:a', 'copy']:
            return source
        print('Выбрано:', selected, flush=True)
        audio = ['-map', '0:' + index, '-disposition:a:0', 'default', *args]
    elif not filters:
        return source
    if details is not None:
        details['mode'] = 'Видео перекодировано' if filters else 'Без перекодирования видео'
    mp4 = filters or source.suffix.lower() in ('.mp4', '.mov', '.m4v')
    target = Path(folder) / ('film.mp4' if mp4 else 'film.mkv')
    cmd = [FF, '-nostdin', '-loglevel', 'error', '-protocol_whitelist',
           'file', '-i', source, '-map', '0:V:0', *audio]
    if filters:
        print(f'Готовлю временную копию {enc.codec.upper()} SDR, {enc.bitrate/1000:g} кбит/с.', flush=True)
        cmd += ['-vf', filters]
        if enc.hardware:
            if run_ffmpeg([*cmd, *enc.arguments(True), target], duration, "Перекодирование") == 0:
                return target
            print('Перехожу на программный кодировщик…', flush=True)
        cmd += ['-y', *enc.arguments(False)]
    else:
        print('Готовлю временную копию без перекодирования видео…', flush=True)
        cmd += ['-c:v', 'copy']
    stage = "Перекодирование" if filters else "Подготовка"
    if run_ffmpeg([*cmd, target], duration, stage):
        raise SystemExit('Не удалось подготовить видео. Исходный файл сохранён.')
    return target

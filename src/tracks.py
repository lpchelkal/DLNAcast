import os
import streaming
from dialogs import dialog
import re
from media_cache import Cache, cache_key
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

NOTIFY = """on run argv
    display notification (item 1 of argv) with title "DLNAcast" subtitle "Видео готово к просмотру"
end run"""


def choose(labels, prompt='Выберите аудиодорожку'):
    n = int(dialog('choose', prompt, *labels))
    if not n:
        raise SystemExit(0)
    return labels[n-1]


def encode_file(source, target, filters, enc, audio, duration):
    cmd = [FF, '-nostdin', '-loglevel', 'error', '-protocol_whitelist',
           'file', '-i', source, '-map', '0:V:0', *audio]
    if filters:
        print(f'Готовлю копию {enc.codec.upper()} SDR, {enc.bitrate/1000:g} кбит/с.', flush=True)
        cmd += ['-vf', filters]
        if enc.hardware:
            if run_ffmpeg([*cmd, *enc.arguments(True), target], duration, "Перекодирование") == 0:
                return target
            print('Перехожу на программный кодировщик…', flush=True)
        cmd += ['-y', *enc.arguments(False)]
    else:
        print('Готовлю копию без перекодирования видео…', flush=True)
        cmd += ['-c:v', 'copy']
    stage = "Перекодирование" if filters else "Подготовка"
    if run_ffmpeg([*cmd, target], duration, stage):
        raise SystemExit('Не удалось подготовить видео. Исходный файл сохранён.')
    return target


def prepare(source, folder, details):
    cfg, enc, sound = load()
    cache = Cache(cfg)
    options, plan, duration = inspect_media(source, cfg, enc)
    selected = details.get('selected')
    if selected not in options:
        selected = choose(list(options)) if len(options) > 1 else next(iter(options), None)
    details['selected'] = selected
    audio = seek_audio = []
    index = None
    copy_audio = True
    if selected:
        details['track'] = selected.split('. ', 1)[-1].rsplit(' · ', 2)[0]
        index, codec, layout = options[selected]
        args = sound.arguments(codec, layout)
        copy_audio = args == ['-c:a', 'copy']
        mapping = ['-map', '0:' + index, '-disposition:a:0', 'default']
        audio = mapping + args
        # Copied audio may start at the preceding video keyframe after input seeking.
        seek_audio = mapping + sound.arguments(codec, layout, allow_copy=False)
        print('Выбрано:', selected, flush=True)

    filters = None
    if plan:
        def current_key():
            return cache_key(source, index, plan.filters, enc, sound)

        key = current_key()
        ready = cache.find(key)
        direct = 'Без конвертации видео'
        later = 'Перекодировать заранее'
        if ready:
            watch = 'Смотреть готовую копию'
            if choose([watch, direct], 'Для выбранной озвучки есть готовая копия.') == watch:
                # Ссылка сохраняет файл на время просмотра даже при очистке кэша.
                local = Path(folder) / 'cached.mp4'
                os.link(ready, local)
                details['mode'] = 'Готовая копия из кэша'
                print('Использую готовую копию.', flush=True)
                return local
        else:
            actions = ['Перекодировать и смотреть']
            try:
                if cfg.getboolean('streaming', 'enabled', fallback=True):
                    actions.append(streaming.LABEL)
            except ValueError as exc:
                raise SystemExit(f'Проверь [streaming] enabled — {exc}')
            if cache.enabled:
                actions.insert(1, later)
            actions.append(direct)
            choice = choose(actions, plan.warning)
            if choice == streaming.LABEL:
                live = streaming.Live(cfg, FF, source, folder, plan.filters, enc, audio,
                                      duration, cache, key, current_key, seek_audio=seek_audio)
                details['live'] = live
                details['mode'] = 'Потоковое перекодирование · MPEG-TS'
                return live.path
            if choice == later:
                estimate = (duration or 0) * (enc.bitrate + sound.bitrate) / 8
                def encode(target):
                    encode_file(source, target, plan.filters, enc, audio, duration)
                cache.prepare(key, estimate, encode, current_key)
                print('Видео готово. Для просмотра снова выберите исходный файл и ту же озвучку.')
                subprocess.run(['/usr/bin/osascript', '-e', NOTIFY, source.name], check=False)
                return None
            if choice != direct:
                filters = plan.filters

    if not filters and len(options) < 2 and (copy_audio or 'audio' not in cfg):
        return source
    details['mode'] = 'Видео перекодировано' if filters else 'Без перекодирования видео'
    mp4 = filters or source.suffix.lower() in ('.mp4', '.mov', '.m4v')
    target = Path(folder) / ('film.mp4' if mp4 else 'film.mkv')
    return encode_file(source, target, filters, enc, audio, duration)

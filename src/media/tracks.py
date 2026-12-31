from ui.i18n import tr
import os
from playback import streaming
from media import subtitles
from ui.dialogs import dialog
import re
from media.media_cache import Cache, cache_key
from media.video import conversion
from ui.progress import duration_seconds, run_ffmpeg
from dlna.profile_config import load
import subprocess
from pathlib import Path
from paths import PROJECT_ROOT

BIN = PROJECT_ROOT / '.deps/imageio_ffmpeg/binaries'
FF = next(BIN.glob('ffmpeg-*'), None)
LANG = {'rus':tr('Russian'),'eng':tr('English'),'ukr':tr('Ukrainian'),'jpn':tr('Japanese'),
        'fra':tr('French'),'fre':tr('French'),'spa':tr('Spanish'),'deu':tr('German'),
        'ger':tr('German'),'kor':tr('Korean'),'und':tr('Unknown language')}

def inspect_media(source):
    if not FF:
        raise SystemExit(tr('FFmpeg not found in DLNAcast/.deps'))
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
        raise SystemExit(tr('Could not read the video. Check that the download is complete.'))
    return result, info, duration_seconds(info)

NOTIFY = """on run argv
    display notification (item 1 of argv) with title "DLNAcast" subtitle (item 2 of argv)
end run"""


def choose(labels, prompt=tr('Choose an audio track')):
    n = int(dialog('choose', prompt, *labels))
    if not n:
        raise SystemExit(0)
    return labels[n-1]


def encode_file(source, target, filters, enc, audio, duration, *, subtitle=None, cwd=None):
    cmd = [FF, '-nostdin', '-loglevel', 'error', '-protocol_whitelist',
           'file', '-i', source, *subtitles.video_args(filters, subtitle, pixel=enc.pixel), *audio]
    if filters:
        print(tr('Preparing an {} SDR copy at {:g} kbps.', enc.codec.upper(), enc.bitrate / 1000), flush=True)
        if enc.hardware:
            if run_ffmpeg([*cmd, *enc.arguments(True), target], duration, tr('Converting'), cwd=cwd) == 0:
                return target
            print(tr('Switching to software encoding…'), flush=True)
        cmd += ['-y', *enc.arguments(False)]
    else:
        print(tr('Preparing a copy without re-encoding the video…'), flush=True)
        cmd += ['-c:v', 'copy']
    stage = tr('Converting') if filters else tr('Preparing')
    if run_ffmpeg([*cmd, target], duration, stage, cwd=cwd):
        raise SystemExit(tr('Could not prepare the video. The original file is unchanged.'))
    return target


def prepare(source, folder, details):
    cfg, enc, sound = load()
    cache = Cache(cfg)
    options, info, duration = inspect_media(source)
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
        print(tr('Selected:'), selected, flush=True)

    captions = subtitles.embedded(info, LANG)
    label = details.get('subtitle')
    if captions and label not in captions and label != subtitles.OFF:
        label = choose([subtitles.OFF, *captions], tr('Choose subtitles'))
    details['subtitle'] = label
    subtitle = captions.get(label)
    if subtitle:
        details['subtitle_label'] = label
        print(tr('Subtitles:'), label, flush=True)
        if subtitle.codec in subtitles.TEXT:
            link = Path(folder) / 'subtitle-source'
            if not link.is_symlink():
                link.symlink_to(source.resolve())

    plan = conversion(info, cfg, enc, subtitles=bool(subtitle))
    filters = plan.filters if plan else None

    def encode(target):
        return encode_file(source, target, filters, enc, audio, duration,
                           subtitle=subtitle, cwd=folder)

    if plan:
        def current_key():
            selection = (index, subtitle.index) if subtitle else index
            return cache_key(source, selection, plan.filters, enc, sound)

        key = current_key()
        ready = cache.find(key)
        direct = tr('Keep original video')
        later = tr('Convert for later')
        if ready:
            watch = tr('Play cached copy')
            if subtitle or choose([watch, direct], tr('A cached copy is available for this audio track.')) == watch:
                # Ссылка сохраняет файл на время просмотра даже при очистке кэша.
                local = Path(folder) / 'cached.mp4'
                os.link(ready, local)
                details['mode'] = tr('Cached copy')
                print(tr('Using the cached copy.'), flush=True)
                return local
            filters = None
        else:
            actions = [tr('Convert and play')]
            try:
                if cfg.getboolean('streaming', 'enabled', fallback=True):
                    actions.append(streaming.LABEL)
            except ValueError as exc:
                raise SystemExit(tr('Check enabled in [streaming] — {}', exc))
            if cache.enabled:
                actions.insert(1, later)
            if not subtitle:
                actions.append(direct)
            choice = choose(actions, plan.warning)
            if choice == streaming.LABEL:
                live = streaming.Live(cfg, FF, source, folder, plan.filters, enc, audio,
                                      duration, cache, key, current_key, seek_audio=seek_audio, subtitle=subtitle)
                details['live'] = live
                details['mode'] = tr('Live transcoding · MPEG-TS')
                return live.path
            if choice == later:
                estimate = (duration or 0) * (enc.bitrate + sound.bitrate) / 8
                cache.prepare(key, estimate, encode, current_key)
                print(tr('Your video is ready. Select the original file and the same tracks to play it.'))
                subprocess.run(['/usr/bin/osascript', '-e', NOTIFY, source.name, tr('Video ready to play')], check=False)
                return None
            if choice == direct:
                filters = None

    if not filters and len(options) < 2 and (copy_audio or 'audio' not in cfg):
        return source
    details['mode'] = tr('Converted video') if filters else tr('Original video stream')
    mp4 = filters or source.suffix.lower() in ('.mp4', '.mov', '.m4v')
    target = Path(folder) / ('film.mp4' if mp4 else 'film.mkv')
    return encode(target)

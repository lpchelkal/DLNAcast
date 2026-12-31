"""Подбор параметров FFmpeg для профиля телевизора."""
from ui.i18n import tr
import configparser
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Conversion:
    filters: str
    warning: str


def conversion(info, cfg, enc, *, subtitles=False):
    try:
        check = 'video' in cfg and cfg['video'].getboolean('enabled', True)
        if not check and not subtitles:
            return None
        if check:
            profile = cfg['video']
            width, height = int(profile['max_width']), int(profile['max_height'])
            hdr = profile.getboolean('hdr', False)
            codecs = profile['codecs'].lower().replace(',', ' ').split()
            formats = profile['pixel_formats'].lower().replace(',', ' ').split()
            if min(width, height) < 2 or enc.codec not in codecs or enc.pixel not in formats:
                raise ValueError(tr('Frame dimensions must be at least 2 pixels and the profile must support {}, {}', enc.codec, enc.pixel))
    except (OSError, configparser.Error, KeyError, ValueError) as exc:
        raise SystemExit(tr('Check [video] in config.ini — {}', exc))

    line = next((s for s in info.splitlines() if 'Video: ' in s and 'attached pic' not in s), '')
    desc = re.search(r'Video: (\w+)[^,]*,\s*(\w+)', line)
    size = re.search(r',\s*(\d+)x(\d+)\b', line)
    if not desc or not size:
        raise SystemExit(tr('FFmpeg could not determine the video format or frame size.'))
    codec, pixel = desc.groups()
    w, h = map(int, size.groups())
    is_hdr = 'smpte2084' in line or 'arib-std-b67' in line
    reasons = []
    if check:
        if w > width or h > height:
            reasons.append(tr('Frame size {}×{} exceeds the limit of {}×{}.', w, h, width, height))
        if codec not in codecs:
            reasons.append(tr('The profile does not include the {} codec.', codec.upper()))
        if pixel not in formats:
            reasons.append(tr('The profile does not include the {} pixel format.', pixel))
        if is_hdr and not hdr:
            reasons.append(tr('The profile does not support HDR.'))
    else:
        width, height = w, h
    if not reasons and not subtitles:
        return None

    ratio = min(1, width / w, height / h)
    out_w, out_h = (max(2, round(n * ratio / 2) * 2) for n in (w, h))
    out_w, out_h = min(out_w, width // 2 * 2), min(out_h, height // 2 * 2)
    filters = [f'scale={out_w}:{out_h}:flags=lanczos']
    if is_hdr:
        filters += ['zscale=transfer=linear:npl=100', 'format=gbrpf32le',
                    'zscale=primaries=bt709', 'tonemap=tonemap=mobius:desat=2',
                    'zscale=transfer=bt709:matrix=bt709:range=limited:dither=error_diffusion']
    filters.append('format=' + enc.pixel)
    output = f'{out_w}×{out_h}, {enc.codec.upper()}, {enc.pixel}, SDR'
    warning = (tr('Subtitles will be burned into the video. This requires re-encoding.')
               if subtitles else tr('This video may not play on the TV.'))
    if reasons:
        warning += '\n\n' + '\n'.join('• ' + reason for reason in reasons)
    warning += tr('\n\nOutput — {}.', output)
    warning += tr('\nPreparing the entire video may take tens of minutes.')
    if not subtitles:
        warning += tr('\nAudio settings apply to all modes.')
    return Conversion(','.join(filters), warning)

"""Подбор параметров FFmpeg для профиля телевизора."""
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
                raise ValueError(f'Нужны размеры от 2 пикселей и поддержка {enc.codec}, {enc.pixel}')
    except (OSError, configparser.Error, KeyError, ValueError) as exc:
        raise SystemExit(f'Проверь [video] в config.ini — {exc}')

    line = next((s for s in info.splitlines() if 'Video: ' in s and 'attached pic' not in s), '')
    desc = re.search(r'Video: (\w+)[^,]*,\s*(\w+)', line)
    size = re.search(r',\s*(\d+)x(\d+)\b', line)
    if not desc or not size:
        raise SystemExit('FFmpeg не определил формат или размеры видео.')
    codec, pixel = desc.groups()
    w, h = map(int, size.groups())
    is_hdr = 'smpte2084' in line or 'arib-std-b67' in line
    reasons = []
    if check:
        if w > width or h > height:
            reasons.append(f'Размер кадра {w}×{h} превышает предел {width}×{height}.')
        if codec not in codecs:
            reasons.append(f'Кодек {codec.upper()} отсутствует в профиле.')
        if pixel not in formats:
            reasons.append(f'Формат пикселей {pixel} отсутствует в профиле.')
        if is_hdr and not hdr:
            reasons.append('Профиль не поддерживает HDR.')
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
    warning = ('Субтитры будут встроены в изображение. Для этого нужно перекодировать видео.'
               if subtitles else 'Видео может не воспроизводиться на телевизоре.')
    if reasons:
        warning += '\n\n' + '\n'.join('• ' + reason for reason in reasons)
    warning += f'\n\nПосле конвертации — {output}.'
    warning += '\nПодготовка всей записи может занять десятки минут.'
    if not subtitles:
        warning += '\nНастройки звука применяются во всех режимах.'
    return Conversion(','.join(filters), warning)

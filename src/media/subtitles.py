"""Embedded subtitle discovery and FFmpeg video mapping."""
from ui.i18n import tr
from dataclasses import dataclass
import re

OFF = tr('No subtitles')
TEXT = {'subrip': 'SRT', 'srt': 'SRT', 'ass': 'ASS', 'ssa': 'SSA',
        'mov_text': 'MP4 Text', 'webvtt': 'WebVTT', 'text': 'Text'}
BITMAP = {'hdmv_pgs_subtitle': 'PGS', 'dvd_subtitle': 'DVD',
          'dvb_subtitle': 'DVB', 'xsub': 'XSUB'}


@dataclass(frozen=True)
class Track:
    index: int
    ordinal: int
    codec: str


def embedded(info, languages):
    result = {}
    ordinal = 0
    for block in re.split(r'(?m)^\s*Stream #0:', info)[1:]:
        match = re.match(r'(\d+)(?:\[.*?\])?(?:\((.*?)\))?: Subtitle: ([\w]+)(.*)', block)
        if not match:
            continue
        index, lang, codec, flags = match.groups()
        track = Track(int(index), ordinal, codec)
        ordinal += 1  # The subtitles filter counts all subtitle streams, including bitmap tracks.
        kind = TEXT.get(codec) or BITMAP.get(codec)
        if not kind:
            print(tr('Skipping unsupported subtitle track #{} ({}).', index, codec))
            continue
        title = re.search(r'(?im)^\s*title\s*:[ \t]*(.+)$', block)
        parts = [languages.get(lang or 'und', lang), title[1].strip() if title else '', kind]
        if '(forced)' in flags:
            parts.append(tr('Forced'))
        if '(hearing impaired)' in flags:
            parts.append(tr('Hearing impaired'))
        label = f'{len(result)+1}. ' + ' · '.join(p for p in parts if p)
        result[label] = track
    return result


def video_args(filters, track=None, offset=0, *, pixel='yuv420p'):
    """Use a fixed local symlink in the session directory, never a filename in filter syntax."""
    if not track:
        return ['-map', '0:V:0'] + (['-vf', filters] if filters else [])
    if track.codec in BITMAP:
        graph = (f'[0:V:0]{filters},split[base][ref];'
                 f'[0:{track.index}][ref]scale=rw:rh[sub];'
                 f'[base][sub]overlay=eof_action=pass:format=auto,format={pixel}[out]')
        return ['-filter_complex', graph, '-map', '[out]']
    # Input seeking resets video timestamps, but libass reads the original timeline.
    render = f'subtitles=filename=subtitle-source:si={track.ordinal}'
    if offset:
        render = f'setpts=PTS+{offset}/TB,{render},setpts=PTS-{offset}/TB'
    return ['-map', '0:V:0', '-vf', f'{filters},{render}']

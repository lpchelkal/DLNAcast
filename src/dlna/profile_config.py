from ui.i18n import tr
import configparser
import re
from dataclasses import dataclass
from dlna.connection import CONFIG


PROFILE_KEYS = {
    'video': ('max_width', 'max_height', 'codecs', 'pixel_formats', 'hdr'),
    'transcoding': ('video_codec', 'pixel_format'),
    'audio': ('codec', 'channels'),
}


def device_path(path, target):
    if not re.fullmatch(r'[a-f0-9-]+|(?:[0-9]{1,3}\.){3}[0-9]{1,3}', target):
        raise ValueError(tr('Invalid device ID'))
    return path.parent / 'devices' / (target + '.ini')


def rate(value):
    match = re.fullmatch(r'([1-9][0-9]*)([kKmM]?)', value)
    if not match:
        raise ValueError(tr('Invalid bitrate {}. Examples: 9000k, 16M', value))
    return int(match[1]) * {'': 1, 'k': 1000, 'm': 1000000}[match[2].lower()]


@dataclass(frozen=True)
class Encoding:
    codec: str = 'h264'
    bitrate: int = 9000000
    maximum: int = 16000000
    pixel: str = 'yuv420p'
    hardware: bool = True

    def arguments(self, hardware):
        args = ['-b:v', str(self.bitrate), '-maxrate', str(self.maximum),
                '-bufsize', str(self.maximum * 3 // 2)]
        if hardware:
            args += ['-c:v', self.codec + '_videotoolbox']
            if self.codec == 'h264':
                args += ['-profile:v', 'high']
            elif self.pixel == 'yuv420p10le':
                args += ['-profile:v', 'main10']
        else:
            args += ['-c:v', 'libx264' if self.codec == 'h264' else 'libx265',
                     '-preset', 'veryfast']
        if self.codec == 'hevc':
            args += ['-tag:v', 'hvc1']
        return args


@dataclass(frozen=True)
class Audio:
    mode: str = 'auto'
    codec: str = 'aac'
    bitrate: int = 192000
    channels: int = 2

    def arguments(self, codec, layout, *, allow_copy=True):
        if allow_copy and self.mode == 'auto' and codec == self.codec and layout in {
                1: ('mono',), 2: ('stereo',), 6: ('5.1', '5.1(side)')}[self.channels]:
            return ['-c:a', 'copy']
        return ['-c:a', self.codec, '-ac', str(self.channels), '-b:a', str(self.bitrate)]


def load(path=CONFIG):
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        with path.open(encoding='utf-8-sig') as f:
            cfg.read_file(f)
        target = cfg.get('tv', 'target', fallback='').lower().removeprefix('uuid:')
        profile = device_path(path, target) if target else None
        if profile and profile.is_file():
            device = configparser.ConfigParser(interpolation=None)
            with profile.open(encoding='utf-8-sig') as f:
                device.read_file(f)
            for section, keys in PROFILE_KEYS.items():
                if section not in cfg:
                    cfg.add_section(section)
                for key in keys:
                    if device.has_option(section, key):
                        cfg[section][key] = device[section][key]
        t = cfg['transcoding'] if 'transcoding' in cfg else {}
        enc = Encoding(t.get('video_codec','h264').lower(), rate(t.get('video_bitrate','9000k')),
                       rate(t.get('max_bitrate','16000k')), t.get('pixel_format','yuv420p').lower(),
                       cfg.getboolean('transcoding','hardware_acceleration',fallback=True))
        if enc.codec not in ('h264','hevc') or enc.pixel not in ('yuv420p','yuv420p10le'):
            raise ValueError(tr('Select h264 or hevc and yuv420p or yuv420p10le'))
        if enc.codec == 'h264' and enc.pixel != 'yuv420p':
            raise ValueError(tr('Select yuv420p for H.264'))
        if enc.maximum < enc.bitrate:
            raise ValueError(tr('max_bitrate must be at least video_bitrate'))
        a = cfg['audio'] if 'audio' in cfg else {}
        audio = Audio(a.get('mode','auto').lower(), a.get('codec','aac').lower(),
                      rate(a.get('bitrate','192k')), int(a.get('channels','2')))
        if audio.mode not in ('auto','encode') or audio.codec not in ('aac','ac3') or audio.channels not in (1,2,6):
            raise ValueError(tr('Use auto/encode, aac/ac3 and 1, 2 or 6 channels in [audio]'))
        if audio.codec == 'ac3' and audio.bitrate not in {n*1000 for n in
                (32,40,48,56,64,80,96,112,128,160,192,224,256,320,384,448,512,576,640)}:
            raise ValueError(tr('Use a standard AC3 bitrate such as 192k or 448k'))
        return cfg, enc, audio
    except (OSError, configparser.Error, ValueError) as exc:
        raise SystemExit(tr('Check {} — {}', path.name, exc))

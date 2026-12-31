"""Interactive discovery and per-renderer configuration."""
from ui.i18n import tr
from dlna import catalog
import configparser
import io
import os
import re
import tempfile
import subprocess
from pathlib import Path

from dlna.connection import CONFIG, capabilities, scan, settings
from ui.dialogs import dialog
from dlna.profile_config import device_path, load, PROFILE_KEYS


def recommend(tv, sink):
    matched = catalog.match(tv)
    use_dlna = True
    if matched:
        model, entry = matched
        use_dlna = entry['confidence'] == 'baseline'
        width, height, ten_bit, hdr = catalog.PRESETS[entry['preset']]
        sources = [tr('Profile {} · {} · {}', model, entry['year'], catalog.CONFIDENCE[entry['confidence']])]
    else:
        width, height, ten_bit, hdr = catalog.PRESETS['fhd']
        sources = [tr('Standard Full HD profile')]
    codecs = 'h264, hevc' if width == 3840 else 'h264'
    audio = 'aac'
    video = [s.strip().upper() for s in sink.split(',') if s.strip().lower().startswith('http-get:*:video/')]
    profiles = set(re.findall(r'DLNA\.ORG_PN=([A-Z0-9_]+)', ','.join(video)))
    hevc = any(p.startswith('HEVC_') for p in profiles) or any(
        s.split(':')[2] in ('VIDEO/HEVC', 'VIDEO/H265') for s in video)
    if use_dlna and hevc:
        codecs = 'h264, hevc'
        sources.append(tr('HEVC over DLNA'))
    if use_dlna and any(re.search(r'(?:^|_)(?:UHD|2160P|4K)(?:_|$)', p)
           for p in profiles if p.startswith(('AVC_', 'HEVC_'))):
        width, height = 3840, 2160
        sources.append(tr('UHD over DLNA'))
    aac = any('AAC' in p for p in profiles) or 'audio/aac' in sink.lower()
    ac3 = any('_AC3' in p for p in profiles) or 'audio/ac3' in sink.lower()
    if ac3 and not aac:
        audio = 'ac3'
        sources.append(tr('AC3 over DLNA'))
    elif aac:
        sources.append(tr('AAC over DLNA'))
    return {
        'video': dict(max_width=str(width), max_height=str(height), codecs=codecs,
                      pixel_formats='yuv420p, yuvj420p' + (', yuv420p10le' if ten_bit else ''),
                      hdr='yes' if hdr else 'no'),
        'transcoding': dict(video_codec='h264', pixel_format='yuv420p'),
        'audio': dict(codec=audio, channels='2'),
    }, ' · '.join(sources)


def serialize(profile):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_dict(profile)
    out = io.StringIO()
    cfg.write(out)
    return out.getvalue()


def validate(text):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string(text)
    if cfg.defaults() or set(cfg.sections()) != set(PROFILE_KEYS):
        raise ValueError(tr('The [video], [transcoding] and [audio] sections are required.'))
    for section, keys in PROFILE_KEYS.items():
        if set(cfg[section]) != set(keys):
            raise ValueError(tr('[{}] requires the following fields — {}.', section, ', '.join(keys)))
    v, t, a = cfg['video'], cfg['transcoding'], cfg['audio']
    if not (2 <= int(v['max_width']) <= 16384 and 2 <= int(v['max_height']) <= 16384):
        raise ValueError(tr('Frame dimensions must be between 2 and 16384.'))
    v.getboolean('hdr')
    if (t['video_codec'] not in ('h264', 'hevc') or
            t['video_codec'] not in v['codecs'].replace(',', ' ').split() or
            t['pixel_format'] not in v['pixel_formats'].replace(',', ' ').split() or
            t['pixel_format'] not in (['yuv420p'] if t['video_codec'] == 'h264' else ['yuv420p','yuv420p10le'])):
        raise ValueError(tr('Check that the codec and pixel format match in [video] and [transcoding].'))
    if a['codec'] not in ('aac','ac3') or a['channels'] not in ('1','2','6'):
        raise ValueError(tr('Choose aac or ac3 and 1, 2 or 6 channels.'))
    return cfg


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile('w', dir=path.parent, encoding='utf-8', delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def with_target(text, target):
    lines = text.splitlines(keepends=True)
    in_tv = False
    for i, line in enumerate(lines):
        if line.strip().startswith('['):
            in_tv = line.strip().startswith('[tv]')
        if in_tv and re.match(r'^\s*target\s*[:=]', line, re.I):
            lines[i] = re.sub(r'(?i)^(\s*target\s*[:=]\s*)[^\r\n]*', lambda m: m[1]+target, line)
            return ''.join(lines)
    raise ValueError(tr('Missing target in [tv].'))


def configure(tv, path, current):
    sink, actions = capabilities(tv)
    if actions and not {'Play', 'SetAVTransportURI'} <= actions:
        raise SystemExit(tr('This device does not advertise playback controls. Select another TV.'))
    if sink and all(re.match(r'http-get:[^:]*:(audio|image)/', item.strip(), re.I)
                    for item in sink.split(',') if item.strip()):
        raise SystemExit(tr('This device only advertises audio or images. Select another TV.'))
    profile = device_path(path, tv.target)
    suggested, source = recommend(tv, sink)
    if profile.exists():
        text = profile.read_text(encoding='utf-8-sig')
        if serialize(suggested).strip() != text.strip():
            choice = dialog('choose', tr('This TV has a saved profile. Which settings would you like to review?'),
                            tr('Saved settings'), tr('New recommendation · ') + source)
            if choice == '0':
                return False
            if choice == '2':
                text = serialize(suggested)
            else:
                source = tr('Saved profile')
        else:
            source = tr('Saved profile')
    elif current:
        cfg, _, _ = load(path)
        # Keep manual overrides from an installation predating device profiles.
        defaults = configparser.ConfigParser(interpolation=None)
        defaults.read(CONFIG.with_name('config.example.ini'), encoding='utf-8')
        for section, keys in PROFILE_KEYS.items():
            for key in keys:
                if cfg.has_option(section, key) and cfg[section][key] != defaults[section][key]:
                    suggested[section][key] = cfg[section][key]
                    source = tr('Includes your current settings')
        text = serialize(suggested)
    else:
        text = serialize(suggested)
    title = f'{tv.name} · {tv.host}\n{tv.manufacturer} {tv.model}'
    commands = ', '.join(sorted(actions & {'Play','Pause','Stop','Seek'})) or tr('unavailable')
    while True:
        try:
            cfg = validate(text)
            v, a = cfg['video'], cfg['audio']
            summary = (tr('{}\nDLNA controls — {}\n\n{}\n{} × {} · {} · {}\nHDR — {} · {} · {} channels\nRecommended values fill in missing device information.', title, commands, source, v['max_width'], v['max_height'], v['codecs'], v['pixel_formats'], v['hdr'], a['codec'].upper(), a['channels']))
            answer = dialog('profile', summary)
            if answer == '0':
                return False
            if answer == '1':
                break
            prompt = title
        except (ValueError, configparser.Error, KeyError) as exc:
            prompt = tr('Check the device profile. {}', exc)
        text = dialog('edit', prompt, text)
        if not text:
            return False
        text += '\n'
        source = tr('Custom settings')
    template = path if path.exists() else CONFIG.with_name('config.example.ini')
    original = template.read_bytes().decode('utf-8')
    updated = with_target(original, tv.target)
    if not profile.exists() or profile.read_text(encoding='utf-8-sig') != text:
        atomic_write(profile, text)
    if template != path or original != updated:
        atomic_write(path, updated)
    print(tr('Selected {} ({}). Profile saved as {}', tv.name, tv.host, profile.name))
    return True


def setup(path=CONFIG):
    try:
        return select_device(path)
    except (OSError, ValueError, configparser.Error, subprocess.CalledProcessError) as exc:
        raise SystemExit(tr('TV setup failed — {}', exc))


def select_device(path):
    address, uid, interface = settings(path) if path.exists() else (None, None, '')
    def current(tv):
        return tv.host == address or tv.target == uid
    while True:
        print(tr('Searching for DLNA devices on the local network…'), flush=True)
        try:
            found = {tv.target: tv for tv in scan(interface=interface)}
        except OSError as exc:
            print(tr('Discovery failed — {}', exc))
            found = {}
        devices = sorted(found.values(), key=lambda t: (not current(t), t.name, t.host))
        if not devices:
            if dialog('retry', tr('No devices found. Check your network, DLNA and VPN settings.')) == '1':
                continue
            return False
        labels = [f'{t.name} · {t.host}' + (tr(' (current)') if current(t) else '') for t in devices]
        index = int(dialog('devices', tr('Select a TV'), *labels))
        if not index:
            return False
        tv = devices[index-1]
        return configure(tv, path, current(tv))

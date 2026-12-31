"""Offline TV recommendations and optional, data-only updates."""
from i18n import tr
import json
import os
from pathlib import Path

import re
import subprocess
import tempfile

BUNDLED = Path(__file__).resolve().parents[1] / 'config/profiles'
DOWNLOAD = Path(__file__).resolve().parents[1] / 'data/profiles.json'
REMOTE = 'https://raw.githubusercontent.com/lpchelkal/DLNAcast/main/config/profiles'
BRANDS = ('lg', 'samsung')
LIMIT = 2 * 1024 * 1024
CONFIDENCE = {
    'tested': tr('tested on the device'),
    'documented': tr('based on specifications, DLNA untested'),
    'baseline': tr('baseline settings, DLNA untested'),
}
# The catalogue selects from fixed presets rather than supplying encoder options.
PRESETS = {
    'fhd': (1920, 1080, False, False),
    'uhd': (3840, 2160, False, False),
    'uhd10': (3840, 2160, True, False),
    'uhd10-hdr10': (3840, 2160, True, True),
}


def validate(data):
    if not isinstance(data, dict) or set(data) != set(BRANDS):
        raise ValueError(tr('Incomplete profile database'))
    versions = set()
    for brand, catalog in data.items():
        if not isinstance(catalog, dict) or catalog.get('brand') != brand:
            raise ValueError(tr('Unexpected manufacturer in {}.json', brand))
        version = catalog.get('version')
        groups = catalog.get('groups')
        if type(version) is not int or version < 1 or not isinstance(groups, list) or not groups:
            raise ValueError(tr('Invalid structure in {}.json', brand))
        versions.add(version)
        seen = set()
        for row in groups:
            if (not isinstance(row, dict) or type(row.get('year')) is not int
                    or not 2010 <= row['year'] <= 2100
                    or not isinstance(row.get('preset'), str) or row['preset'] not in PRESETS
                    or not isinstance(row.get('confidence'), str) or row['confidence'] not in CONFIDENCE
                    or not isinstance(row.get('sources'), list) or not row['sources']
                    or not all(isinstance(s, str) and s.startswith('https://') for s in row['sources'])
                    or not isinstance(row.get('models'), list) or not row['models']):
                raise ValueError(tr('Invalid entry in {}.json', brand))
            for code in row['models']:
                if (not isinstance(code, str) or not re.fullmatch('[A-Z0-9-]{4,32}', code)
                        or code in seen):
                    raise ValueError(tr('Invalid or duplicate model code in {}.json', brand))
                seen.add(code)
    if len(versions) != 1:
        raise ValueError(tr('Profile database versions do not match'))
    return versions.pop()


def read_bounded(path):
    if path.stat().st_size > LIMIT:
        raise ValueError(tr('Profile file is too large'))
    return json.loads(path.read_text(encoding='utf-8'))


def load():
    base = {b: read_bounded(BUNDLED / (b + '.json')) for b in BRANDS}
    version = validate(base)
    if DOWNLOAD.is_file():
        try:
            newer = read_bounded(DOWNLOAD)
            if validate(newer) > version:
                return newer
        except (OSError, ValueError, TypeError, RecursionError):
            print(tr('The update is damaged. Using the bundled database.'))
    return base


def match(tv):
    vendor = tv.manufacturer.strip().upper()
    if not vendor:
        vendor = tv.name.upper().lstrip('[')
    brand = 'samsung' if 'SAMSUNG' in vendor else 'lg' if vendor.startswith('LG') else None
    if not brand:
        return None
    by_code = {code: row for row in load()[brand]['groups'] for code in row['models']}
    for field in (tv.model, tv.name):
        matches = {}
        for token in re.findall('[A-Z0-9]+(?:-[A-Z0-9]+)*', field.upper()):
            if brand == 'samsung':
                # UE55NU7100UXRU, UN55TU7000FXZA, or the bare series name.
                full = re.fullmatch(r'U[EAN]\d{2}([A-Z]{1,2}\d{4})(?:[A-Z][A-Z0-9]{0,7})?', token)
                if full:
                    token = full[1]
            if token in by_code:
                matches[token] = by_code[token]
        if len(matches) == 1:
            return next(iter(matches.items()))
        if matches:
            return None
    return None


def fetch(brand):
    result = subprocess.run(
        ['/usr/bin/curl', '-q', '--silent', '--show-error', '--fail', '--max-time', '15',
         '--max-filesize', str(LIMIT), f'{REMOTE}/{brand}.json'],
        capture_output=True, timeout=20)
    if result.returncode:
        if b'404' in result.stderr:
            raise ValueError(tr('Could not find {}.json on the main branch on GitHub.', brand))
        raise ValueError(tr('Could not download {}.json. {}', brand, result.stderr.decode(errors='replace').strip()))
    if len(result.stdout) > LIMIT:
        raise ValueError(tr('Profile file is too large'))
    return json.loads(result.stdout)


def update():
    try:
        version = validate(load())
        incoming = {brand: fetch(brand) for brand in BRANDS}
        new = validate(incoming)
        if new <= version:
            print(tr('No updates available. Installed version is {}.', version))
            return
        raw = json.dumps(incoming, ensure_ascii=False).encode()
        if len(raw) > LIMIT:
            raise ValueError(tr('Profile database is too large'))
        DOWNLOAD.parent.mkdir(exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=DOWNLOAD.parent, delete=False)
        try:
            with tmp:
                tmp.write(raw)
            os.replace(tmp.name, DOWNLOAD)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        print(tr('Updated profiles to version {}. Run ./cast.sh --devices to review recommendations.', new))
    except (OSError, ValueError, TypeError, RecursionError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(tr('Profile database unchanged. {}', exc))


if __name__ == '__main__':
    update()

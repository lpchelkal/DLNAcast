"""Offline TV recommendations and optional, data-only updates."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = ROOT / 'config/profiles'
DOWNLOAD = ROOT / 'data/profiles.json'
REMOTE = 'https://raw.githubusercontent.com/lpchelkal/DLNAcast/main/config/profiles'
BRANDS = ('lg', 'samsung')
LIMIT = 2 * 1024 * 1024
CONFIDENCE = {
    'tested': 'проверено на устройстве',
    'documented': 'по документации, DLNA не проверено',
    'baseline': 'базовые параметры, DLNA не проверено',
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
        raise ValueError('Неполный комплект профилей')
    versions = set()
    for brand, catalog in data.items():
        if not isinstance(catalog, dict) or catalog.get('brand') != brand:
            raise ValueError(f'Неверный производитель в {brand}.json')
        version = catalog.get('version')
        groups = catalog.get('groups')
        if type(version) is not int or version < 1 or not isinstance(groups, list) or not groups:
            raise ValueError(f'Ошибка структуры {brand}.json')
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
                raise ValueError(f'Некорректная запись в {brand}.json')
            for code in row['models']:
                if (not isinstance(code, str) or not re.fullmatch('[A-Z0-9-]{4,32}', code)
                        or code in seen):
                    raise ValueError(f'Некорректный или повторный код модели в {brand}.json')
                seen.add(code)
    if len(versions) != 1:
        raise ValueError('Версии файлов не совпадают')
    return versions.pop()


def read_bounded(path):
    if path.stat().st_size > LIMIT:
        raise ValueError('Файл профилей слишком большой')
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
            print('Обновление повреждено. Используется встроенная база.')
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
            raise ValueError(f'Файл {brand}.json не найден в ветке main на GitHub.')
        raise ValueError(f'Не удалось скачать {brand}.json. {result.stderr.decode(errors="replace").strip()}')
    if len(result.stdout) > LIMIT:
        raise ValueError('Файл профилей слишком большой')
    return json.loads(result.stdout)


def update():
    try:
        version = validate(load())
        incoming = {brand: fetch(brand) for brand in BRANDS}
        new = validate(incoming)
        if new <= version:
            print(f'Новых профилей нет. Установлена версия {version}.')
            return
        raw = json.dumps(incoming, ensure_ascii=False).encode()
        if len(raw) > LIMIT:
            raise ValueError('База профилей слишком большая')
        DOWNLOAD.parent.mkdir(exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=DOWNLOAD.parent, delete=False)
        try:
            with tmp:
                tmp.write(raw)
            os.replace(tmp.name, DOWNLOAD)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        print(f'База обновлена до версии {new}. Для выбора рекомендаций запустите ./cast.sh --devices.')
    except (OSError, ValueError, TypeError, RecursionError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f'База не изменена. {exc}')


if __name__ == '__main__':
    update()

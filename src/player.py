"""Экран и управление сеансом DLNA."""
import curses
import logging
import os
import re
import sys
import termios
import time
import xml.etree.ElementTree as ET
from http.client import HTTPException

ERRORS = (OSError, HTTPException, ET.ParseError, ValueError)
TRANSITIONS = ('TRANSITIONING', 'LG_TRANSITIONING')
STATES = {'LG_TRANSITIONING': 'Загрузка…', 'PLAYING': '▶ Воспроизведение', 'PAUSED_PLAYBACK': 'Ⅱ Пауза',
          'TRANSITIONING': 'Загрузка…', 'STOPPED': 'Остановлено',
          'NO_MEDIA_PRESENT': 'Нет видео'}
STEPS = {curses.KEY_LEFT: -10, curses.KEY_RIGHT: 10,
         curses.KEY_DOWN: -60, curses.KEY_UP: 60}


def seconds(value):
    match = re.fullmatch(r'(?:(\d+):)?(\d+):([0-5]\d)(?:\.\d+)?', value or '')
    if not match or (match[1] and int(match[2]) >= 60):
        return None
    return int(match[1] or 0)*3600 + int(match[2])*60 + int(match[3])


def clock(n):
    return '--:--:--' if n is None else f'{n//3600:02}:{n//60%60:02}:{n%60:02}'


def draw(win, details, state, pos, total, entry, notice):
    height, width = win.getmaxyx()
    width = max(1, min(width - 3, 92))
    bold = curses.A_BOLD
    accent = curses.color_pair(1) if curses.has_colors() else bold
    rows = [('DLNAcast   /   ' + details['tv'], bold),
            (details['file'], bold)]
    if height >= 13:
        caption = 'Субтитры   ' + details['subtitle_label'] if details.get('subtitle_label') else ''
        rows += [(details['video'], 0), (details['audio'], 0), (details['mode'], 0), (caption, 0)]
    rows.append((STATES.get(state, state), accent | bold))
    if total and pos is not None:
        fraction = min(1, pos / total)
        length = max(1, width - 6)
        filled = int(length * fraction)
        rows.append(('█'*filled + '░'*(length-filled) + f'  {int(fraction*100):3d}%', accent))
    rows.append((clock(pos) + ' / ' + clock(total), bold))
    live = details.get('live')
    if live and height >= 16:
        encoded = int(live.position) + live.offset
        if total:
            fraction = min(1, encoded / total)
            length = max(1, width - 6)
            filled = int(length * fraction)
            rows.append(('█'*filled + '░'*(length-filled) + f'  {int(fraction*100):3d}%', bold))
        ahead = max(0, encoded - pos) if pos is not None else None
        warning = ahead is not None and ahead < live.minimum and live.status is None
        rows.append((f'Кодирование  {clock(encoded)}   {live.speed}   Запас  {clock(ahead)}'
                     + ('  Мало данных' if warning else ''), bold if warning else 0))
    rows += [('Переход  ' + entry + '▏' if entry else notice, accent),
             ('Пробел  Пауза     ← →  10 с     ↓ ↑  1 мин', 0),
             ('12:30 + Enter  Перейти     Esc  Сброс     Q  Выход', 0)]
    win.erase()
    for y, (text, style) in enumerate(rows[:height]):
        text = ''.join(c if c.isprintable() else ' ' for c in text)
        if len(text) > width:
            text = text[:width-1] + '…'
        try:
            win.addstr(y, 1, text, style)
        except curses.error:
            pass  # Размер окна мог измениться между измерением и выводом.
    win.refresh()


def monitor(win, action, url, details):
    if win:
        win.keypad(True)
        try:
            curses.curs_set(0)
            if curses.has_colors():
                curses.use_default_colors()
                curses.init_pair(1, curses.COLOR_CYAN, -1)
        except curses.error:
            pass
    live = details.get('live')
    total, pos = details['duration'], None
    bookmark = details.get('bookmark')
    resume = details.get('resume', 0)
    pending = None
    attempts = 0
    awaiting = 0
    state = entry = notice = ''
    failures = 0
    start = poll = time.monotonic()
    stopped = loading_since = None
    while True:
        now = time.monotonic()
        if live and live.switching:
            stopped = None
            if win:
                draw(win, details, state, pos, total, entry, 'Подготовка видео с новой позиции…')
            time.sleep(.1)
            continue
        if live and live.status not in (None, 0) and not live.switching:
            raise SystemExit('Кодирование прервано. Проверьте свободное место или выберите полную конвертацию.')
        if now >= poll:
            poll = now + (1 if win else 3)
            try:
                current = action('GetTransportInfo').findtext('.//CurrentTransportState')
                if not current:
                    raise ValueError('Missing state')
            except ERRORS as error:
                failures += 1
                stopped = loading_since = None
                poll = time.monotonic() + 3
                logging.warning('Status failed: %s (%d)', type(error).__name__, failures)
                if failures >= 12:
                    raise SystemExit('Телевизор не ответил на 12 запросов подряд.')
                if not win and failures == 1:
                    print('Телевизор не ответил. Повторяю запрос.', flush=True)
            else:
                if failures or current != state:
                    logging.info('TV state: %s', current)
                    if not win:
                        print(current, flush=True)
                failures, state = 0, current
                if live and state in TRANSITIONS:
                    if loading_since is None:
                        loading_since = now
                    elif now - loading_since >= 30:
                        if action('GetPositionInfo').findtext('.//TrackURI') != url:
                            return False
                        logging.warning('TV stalled in %s for 30 seconds', state)
                        action('Stop')
                        raise SystemExit('Телевизор не завершил загрузку за 30 секунд. '
                                         'Сеанс остановлен. Попробуйте «Перекодировать и смотреть».')
                else:
                    loading_since = None
                if state in ('STOPPED', 'NO_MEDIA_PRESENT'):
                    stopped = stopped or now
                    if now - start >= 9 and now - stopped >= 3:
                        return bool(bookmark and bookmark.finished())
                else:
                    stopped = None
                if state in ('PLAYING', 'PAUSED_PLAYBACK'):
                    try:
                        info = action('GetPositionInfo')
                        pos = seconds(info.findtext('.//RelTime'))
                        if live:
                            timeline = live.reconnect
                            raw = pos
                            if pos is not None:
                                pos = timeline.position(raw, paused=state == 'PAUSED_PLAYBACK')
                        else:
                            total = seconds(info.findtext('.//TrackDuration')) or total
                        if pending:
                            expected, deadline = pending
                            if pos is not None and abs(expected - pos) <= 3:
                                notice = ''
                                pending = None
                            elif time.monotonic() > deadline:
                                notice = 'Телевизор не подтвердил переход'
                                pending = None
                        uri = info.findtext('.//TrackURI')
                        if uri and uri != url:
                            return False
                        if live and uri == url and state == 'PLAYING' and timeline is live.reconnect:
                            restore = timeline.correction(raw)
                            if restore is not None:
                                logging.info('Blocked remote seek, restoring %s', clock(restore))
                                try:
                                    action('Seek', Unit='REL_TIME', Target=clock(restore))
                                except ERRORS as error:
                                    timeline.cancel()
                                    logging.warning('Clock restore failed: %s', error)
                        if resume and not awaiting and state == 'PLAYING' and attempts < 3:
                            attempts += 1
                            try:
                                if uri != url:
                                    raise ValueError('Не подтверждён адрес файла')
                                action('Seek', Unit='REL_TIME', Target=clock(resume))
                                awaiting = 1
                                notice = 'Продолжаю с ' + clock(resume)
                            except ERRORS:
                                if attempts >= 3:
                                    notice = 'Телевизор не принял переход на ' + clock(resume)
                                    logging.warning('Resume failed')
                                    if not win:
                                        print(notice, flush=True)
                        elif awaiting:
                            awaiting += 1
                            if pos is not None and pos >= resume - 2:
                                awaiting = resume = 0
                            elif awaiting > 10:
                                notice = 'Телевизор не подтвердил переход на ' + clock(resume)
                                awaiting, attempts = 0, 3
                        if resume and attempts >= 3 and not awaiting and pos is not None and pos >= resume:
                            resume = 0
                        if bookmark and not resume:
                            bookmark.update(pos, total, state)
                    except ERRORS:
                        pos = None
                    poll = time.monotonic() + 1
        if not win:
            time.sleep(max(0, poll - time.monotonic()))
            continue
        draw(win, details, state, pos, total, entry,
             f'Повторяю запрос к телевизору ({failures}/12)' if failures else notice)
        win.timeout(max(1, int(1000 * (poll - time.monotonic()))))
        key = win.getch()
        if key in (ord('q'), ord('Q'), 3):
            raise KeyboardInterrupt
        if key in (27, curses.KEY_BACKSPACE, 127, 8):
            pending = None
            entry = '' if key == 27 else entry[:-1]
            notice = ''
        elif 48 <= key <= 58:
            entry = (entry + chr(key))[:12]
        elif key in STEPS or key in (32, 10, 13, curses.KEY_ENTER):
            try:
                info = action('GetPositionInfo')
                if info.findtext('.//TrackURI') != url:
                    raise ValueError('Телевизор не подтвердил адрес видео')
                if key == 32:
                    current = action('GetTransportInfo').findtext('.//CurrentTransportState')
                    if current == 'PLAYING':
                        action('Pause')
                    elif current == 'PAUSED_PLAYBACK':
                        action('Play', Speed='1')
                    else:
                        raise ValueError('Пауза сейчас недоступна')
                    notice = ''
                else:
                    if key in STEPS:
                        current = seconds(info.findtext('.//RelTime'))
                        if current is None:
                            raise ValueError('Неизвестна позиция воспроизведения')
                        if live:
                            current = live.reconnect.position(current)
                        target = max(0, current + STEPS[key])
                    else:
                        target = seconds(entry)
                        if target is None:
                            raise ValueError('Введите время в формате 12:30 или 1:02:30')
                    if total:
                        target = min(target, total - 1)
                    if live:
                        pending, entry = None, ''
                        timeline = live.reconnect
                        logging.info('Sending terminal seek: %s', clock(target))
                        timeline.request(target)
                        try:
                            action('Seek', Unit='REL_TIME', Target=clock(target))
                        except ERRORS as error:
                            timeline.cancel()
                            logging.warning('Stream Seek rejected: %s', error)
                            notice = f'Телевизор отклонил переход на {clock(target)}'
                            continue
                        pending = (target, time.monotonic() + 6)
                        logging.info('Stream Seek requested: %s', clock(target))
                    else:
                        action('Seek', Unit='REL_TIME', Target=clock(target))
                    resume = awaiting = 0
                    notice = 'Запрошен переход на ' + clock(target)
                    entry = ''
                poll = 0
            except ERRORS as error:
                notice = f'Команда не выполнена — {error}'
                logging.warning('Control failed: %s', type(error).__name__)


def play(action, url, details):
    try:
        if sys.stdin.isatty() and sys.stdout.isatty() and os.getenv('TERM') not in ('', 'dumb', None):
            original = termios.tcgetattr(sys.stdin)
            try:
                return curses.wrapper(monitor, action, url, details)
            except curses.error:
                logging.warning('Terminal UI unavailable')
            finally:
                termios.tcsetattr(sys.stdin, termios.TCSANOW, original)
        return monitor(None, action, url, details)
    except KeyboardInterrupt:
        logging.info('Local stop')
        try:
            info = action('GetPositionInfo')
            if info.findtext('.//TrackURI') == url:
                bookmark = details.get('bookmark')
                if bookmark and bookmark.last is not None:
                    position = seconds(info.findtext('.//RelTime'))
                    if position is not None:
                        live = details.get('live')
                        if live:
                            position = live.reconnect.position(position)
                        bookmark.update(position, bookmark.total, 'STOPPED')
                action('Stop')
        except ERRORS:
            print('Телевизор не подтвердил остановку. Сервер завершает работу.')

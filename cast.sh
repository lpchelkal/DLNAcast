#!/bin/bash
cd "$(dirname "$0")" || exit 1
usage() {
    cat <<'HELP'
DLNAcast — передача видео на телевизор по локальной сети

Использование: ./cast.sh [--help | --devices | --update-profiles | --clean]

Без ключей           Открыть окно выбора видеофайла.
  --help             Показать эту справку и выйти.
  --update-profiles  Обновить базу профилей LG и Samsung с GitHub.
  --devices          Найти телевизоры в сети и настроить выбранное устройство.
  --clean            Без подтверждения удалить все подготовленные копии из кэша
                     и оставшиеся временные файлы DLNAcast. Исходные видео,
                     настройки и история просмотра сохраняются.
                     Во время подготовки или просмотра очистка недоступна.
HELP
}

if [ "$#" -eq 1 ]; then
    case "$1" in
        --help) usage; exit 0 ;;
        --update-profiles) exec /usr/local/bin/python3 src/catalog.py ;;
        --devices) exec /usr/local/bin/python3 src/cast.py --devices ;;
        --clean) exec /usr/local/bin/python3 src/cast.py --clean ;;
    esac
fi
if [ "$#" -ne 0 ]; then
    usage >&2
    exit 2
fi

if [ ! -f config/config.ini ]; then
    /usr/local/bin/python3 src/cast.py --devices || exit $?
    [ -f config/config.ini ] || exit 0
fi
video=$(osascript -e 'POSIX path of (choose file with prompt "DLNAcast — выбери фильм")') || exit 0
/usr/bin/caffeinate -di /usr/local/bin/python3 src/cast.py "$video"

#!/bin/bash
cd "$(dirname "$0")" || exit 1

if [[ $OSTYPE != darwin* ]]; then
    echo "DLNAcast requires macOS / Для DLNAcast нужна macOS" >&2
    exit 1
fi

# Prefer the active environment, then check common macOS installations.
for python in "$(command -v python3)" /opt/homebrew/bin/python3 /usr/local/bin/python3 \
              /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
    [[ -x "$python" ]] || continue
    if [[ "$python" == /usr/bin/python3 ]] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
        continue
    fi
    if "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        exec "$python" src/launcher.py "$@"
    fi
done

echo "Install Python 3.9+ / Установите Python 3.9+ — https://www.python.org/downloads/macos/" >&2
exit 1

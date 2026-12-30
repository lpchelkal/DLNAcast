#!/bin/bash
cd "$(dirname "$0")" || exit 1
video=$(osascript -e 'POSIX path of (choose file with prompt "DLNAcast — выбери фильм")') || exit 0
/usr/bin/caffeinate -di /usr/local/bin/python3 src/cast.py "$video"

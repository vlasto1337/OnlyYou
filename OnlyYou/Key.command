#!/bin/sh
set -u
base=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd) || exit 1
for py in "${ONLYYOU_PYTHON:-}" "$(command -v python3 || :)" /opt/homebrew/bin/python3 /usr/local/bin/python3 "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"; do
    [ -x "$py" ] || continue
    if [ "$py" = /usr/bin/python3 ] && ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
        continue
    fi
    if "$py" -I -B -c 'import sys; sys.exit(sys.version_info[:2] < (3,10))' >/dev/null 2>&1; then
        exec "$py" -I -B "$base/studio/runtime.py" key
    fi
done
printf '%s\n' 'Нужен Python 3.10 или новее. Попросите агента настроить Python по modules/SETUP.md.' 'Ключ сюда вводить не нужно.'
exit 2

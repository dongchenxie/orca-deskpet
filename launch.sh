#!/bin/sh
set -eu

dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
# Desktop launchers can have a shorter PATH than an interactive shell.
if ! command -v orca-ide >/dev/null 2>&1 && [ -x "$HOME/bin/orca-ide" ]; then
    export PATH="$HOME/bin:$PATH"
fi
export GDK_BACKEND="${GDK_BACKEND:-x11}"
exec /usr/bin/python3 -B "$dir/companion.py" "$@"

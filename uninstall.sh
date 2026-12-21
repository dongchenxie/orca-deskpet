#!/bin/sh
set -eu

data=${XDG_DATA_HOME:-"$HOME/.local/share"}
case "$data" in
    /*) ;;
    *) echo "XDG_DATA_HOME must be an absolute path." >&2; exit 1 ;;
esac
target="$data/applications/orca-deskpet.desktop"
if [ ! -e "$target" ] && [ ! -L "$target" ]; then
    exit 0
fi
if [ -L "$target" ] || [ ! -f "$target" ] || ! grep -Fxq 'X-Orca-Deskpet-Launcher=true' "$target"; then
    printf 'Refusing to remove an unrelated entry at %s\n' "$target" >&2
    exit 1
fi
rm -- "$target"
printf 'Removed %s\n' "$target"

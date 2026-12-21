#!/bin/sh
set -eu

exec /usr/bin/python3 -I -B - "$0" <<'PY'
import os
import sys
import tempfile
from pathlib import Path

root = Path(sys.argv[1]).resolve().parent
launcher = root / "launch.sh"
if not launcher.is_file():
    sys.exit("Run install.sh from a complete Orca Deskpet checkout.")

data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
if not data.is_absolute():
    sys.exit("XDG_DATA_HOME must be an absolute path.")
target = data / "applications/orca-deskpet.desktop"
marker = "X-Orca-Deskpet-Launcher=true"
if target.is_symlink() or (target.exists() and
        (not target.is_file() or marker.encode() not in target.read_bytes().splitlines())):
    sys.exit(f"Refusing to overwrite an unrelated entry at {target}")

# Exec uses double-quoted arguments, then desktop file escaping applies to all keys.
def escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")

command = "".join("\\" + c if c in '\\"$`' else c for c in str(launcher)).replace("%", "%%")
entry = f"""[Desktop Entry]
Type=Application
Name=Orca Deskpet · GPT娘
Comment=Show Orca activity and questions on your desktop
Comment[zh_CN]=在桌面查看 Orca 任务和待回答的问题
Keywords=Orca;Deskpet;GPT;GPT娘;桌宠;
Exec=/bin/sh "{escape(command)}"
Icon={escape(root / 'icon.png')}
Terminal=false
Categories=Utility;
{marker}
"""

target.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
    staged = Path(tmp) / target.name
    staged.write_text(entry, encoding="utf-8")
    staged.replace(target)
print(f"Installed {target}")
PY

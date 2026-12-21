"""Run with /usr/bin/python3 -B checks/one_pet.py. Uses a private Xvfb."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

here = Path(__file__).resolve()
if sys.argv[1:] != ["--isolated"]:
    with tempfile.TemporaryDirectory() as scratch:
        env = dict(
            os.environ,
            XDG_RUNTIME_DIR=scratch,
            XDG_CONFIG_HOME=scratch + "/config",
            XDG_DATA_HOME=scratch + "/data",
            XDG_CACHE_HOME=scratch + "/cache",
            NO_AT_BRIDGE="1",
            GDK_BACKEND="x11",
        )
        for key in ("AT_SPI_BUS_ADDRESS", "DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY"):
            env.pop(key, None)
        result = subprocess.run(
            [
                "xvfb-run",
                "-a",
                "-s",
                "-screen 0 2560x900x24",
                sys.executable,
                "-B",
                str(here),
                "--isolated",
            ],
            env=env,
        )
    sys.exit(result.returncode)

assert os.environ["NO_AT_BRIDGE"] == "1"
sys.path.insert(0, str(here.parents[1]))
from companion import PREFS, Companion, Gdk, Gtk, Overlay


def settle():
    until = time.monotonic() + 0.15
    while time.monotonic() < until:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.003)


def area(x=None, y=None):
    r = Gdk.Rectangle()
    r.x, r.y, r.width, r.height = (1280 if x is not None and x >= 1280 else 0), 0, 1280, 900
    return r


def check(left):
    settle()
    windows = [w for w in Gtk.Window.list_toplevels() if isinstance(w, Overlay)]
    assert set(windows) == {pet, pet.card}, [w.get_title() for w in windows]
    for w in windows:
        assert w.get_visible()
        x, y = w.get_position()
        width, height = w.get_size()
        assert left <= x and x + width <= left + 1280 and 0 <= y <= 900 - height, (
            left,
            x,
            y,
            width,
            height,
        )


def drag(x, y):
    start_x, start_y = pet.get_position()
    event = SimpleNamespace(
        button=1, type=Gdk.EventType.BUTTON_PRESS, x_root=start_x + 90, y_root=start_y + 80
    )
    pet.down(None, event)
    event.x_root, event.y_root = x + 90, y + 80
    pet.drag(None, event)
    # Exercise position persistence without ever starting a live monitor.
    with patch.object(pet, "demo", False):
        pet.up(None, event)
    saved = json.loads(PREFS.read_text())
    assert (saved["x"], saved["y"]) == (x, y)
    check(area(x).x)
    assert tuple(pet.get_position()) == (x, y), pet.get_position()


monitors = [
    SimpleNamespace(get_workarea=lambda x=x: area(x), get_model=lambda x=x: "mock" + str(x))
    for x in (0, 1280)
]
with (
    patch.object(Companion, "workarea", staticmethod(area)),
    patch.object(Gdk.Display, "get_n_monitors", return_value=2),
    patch.object(Gdk.Display, "get_monitor", side_effect=lambda i: monitors[i]),
    patch.object(
        Gdk.Display, "get_monitor_at_point", side_effect=lambda x, y: monitors[int(x >= 1280)]
    ),
):
    pet = Companion(demo=True)
    check(0)
    drag(1900, 600)
    drag(345, 535)
    drag(1732, 507)
    pet.monitors_changed()
    check(1280)
    pet.move_to_corner()
    check(1280)
    print("PASS: one GTK pet and one card, dragged left → right → left → right.")

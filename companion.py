#!/usr/bin/python3
"""A local, transparent desktop companion for Orca on Linux/X11."""

import argparse
import fcntl
import json
import math
import os
import re
import signal
import threading
import time
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

import native_form
from choices import STYLE, Choices
from mailbox_view import STYLE as MAIL_STYLE
from mailbox_view import Mail
from motion import (
    ASK,
    FAIL,
    FRAME_MS,
    IDLE,
    JUMP,
    LEFT,
    REVIEW,
    RIGHT,
    WAVE,
    WORK,
    Inbox,
    frame,
    gaze,
)
from orca_state import Monitor, Notice, Question, Snapshot, navigate

ROOT = Path(__file__).resolve().parent
STYLE += MAIL_STYLE
PREFS = Path(GLib.get_user_config_dir()) / "orca-gpt-pet" / "display.json"
SELECTION = PREFS.with_name("skin.txt")
SKINS = Path(GLib.get_user_data_dir()) / "orca-deskpet" / "skins"
CSS = b"""
window.companion { background-color: transparent; border: none; box-shadow: none; }
.companion label, .companion button {
  font-family: "Inter", "Noto Sans CJK SC", sans-serif;
  font-size: 13px; color: #242426; text-shadow:none;
}
.companion label.kicker {font-size:12px; font-weight:600; color:#62626b;}
.companion label.head {font-size:15px; font-weight:700; color:#18181a;}
.companion label.body {color:#55555e; font-size:13px;}
.companion button {
  min-width:0; min-height:0; padding:7px 12px; margin:0;
  background-image:none; background-color:#f3f3f4; color:#29292e;
  border:0; border-radius:16px; box-shadow:none; outline:none;
}
.companion button label {font-size:13px; font-weight:500;}
.companion button:hover {background-color:#e8e8eb;}
.companion button.primary {background-color:#1c1c1e;}
.companion button.primary:hover {background-color:#38383b;}
.companion button.primary label {color:white; font-weight:600;}
.companion button.tiny {padding:0; min-width:26px; min-height:26px; background-color:transparent;}
.companion button.tiny label {font-size:17px;color:#6a6a72;}
.companion button.tiny:hover {background-color:#efeff0;}
.companion button:disabled {opacity:.52;}
"""


def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    for cx, cy, a in (
        (x + w - r, y + r, -90),
        (x + w - r, y + h - r, 0),
        (x + r, y + h - r, 90),
        (x + r, y + r, 180),
    ):
        cr.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
    cr.close_path()


def clear(cr):
    cr.save()
    cr.set_operator(cairo.OPERATOR_CLEAR)
    cr.paint()
    cr.restore()


class Overlay(Gtk.Window):
    def __init__(self, title):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_title(title)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_app_paintable(True)
        self.stick()
        self.get_style_context().add_class("companion")
        v = self.get_screen().get_rgba_visual()
        if v:
            self.set_visual(v)


def button(box, text, handler, style=None, hint=None):
    w = Gtk.Button.new_with_label(text)
    w.set_can_focus(False)
    if style:
        w.get_style_context().add_class(style)
    if hint:
        w.set_tooltip_text(hint)
    w.connect("clicked", lambda *_: handler())
    box.pack_start(w, False, False, 0)
    return w


def label(box, text, style="body", lines=1, expand=False):
    w = Gtk.Label(label=text, xalign=0, yalign=0.5)
    w.set_single_line_mode(lines == 1)
    w.set_line_wrap(lines > 1)
    w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    w.set_ellipsize(Pango.EllipsizeMode.END)
    w.set_lines(lines)
    w.set_max_width_chars(32)
    w.get_style_context().add_class(style)
    box.pack_start(w, expand, True, 0)
    return w


class Card(Overlay):
    def __init__(self, pet):
        super().__init__("GPT娘 · Orca")
        self.pet = pet
        self.anchor = pet
        self.signature = None
        self.editor = None
        self.drafts = {}
        self.pending = None
        self.note = ""
        self.locked = set()
        self.mode = "work"
        self.tab = None
        self.mail = Mail(self)
        self.connect("hide", lambda *_: self.set_accept_focus(False))
        self.connect("delete-event", lambda *_: (self.hide(), True)[1])
        self.connect("draw", self.paint)
        self.connect("size-allocate", lambda *_: self.place())
        self.set_size_request(380, -1)

    def paint(self, _, cr):
        clear(cr)
        w, h = self.get_size()
        for i in range(1, 10):
            rounded(cr, 11 - i, 14 - i, w - 22 + 2 * i, h - 22 + 2 * i, 17 + i)
            cr.set_source_rgba(0.06, 0.05, 0.1, 0.014)
            cr.fill()
        rounded(cr, 11, 11, w - 22, h - 22, 18)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_line_width(1)
        cr.set_source_rgba(0.1, 0.1, 0.12, 0.12)
        cr.stroke()
        return False

    def place(self):
        x, y = self.anchor.get_position()
        pw, ph = self.anchor.get_size()
        w, h = self.get_size()
        area = self.pet.workarea(x + pw // 2, y + ph // 2)
        px = x + pw // 2 - w // 2
        py = y - h + 10
        if py < area.y:
            py = y + ph
        if py + h > area.y + area.height:
            py = y + (ph - h) // 2
            px = x + pw - 12 if x < area.x + area.width // 2 else x - w + 12
        self.move(
            max(area.x, min(px, area.x + area.width - w)),
            max(area.y, min(py, area.y + area.height - h)),
        )
        if self.get_window() and w > 24 and h > 24:
            region = cairo.Region(cairo.RectangleInt(11, 11, w - 22, h - 22))
            self.get_window().input_shape_combine_region(region, 0, 0)
            if not self.get_screen().is_composited():
                self.get_window().shape_combine_region(region, 0, 0)

    def toggle(self):
        if self.get_visible():
            self.hide()
        else:
            if self.mode == "alert":
                self.mode = "work"
            self.open()

    def at(self, window):
        if self.anchor == window:
            self.toggle()
        else:
            self.anchor = window
            self.open()

    def open(self):
        self.refresh()
        self.place()
        self.show_all()
        GLib.idle_add(self.place)

    def editing(self):
        return self.editor and any(s.other or s.picks for s in self.editor.sections)

    def update_tab(self):
        if self.tab:
            count = len(self.mail.unread)
            self.tab.set_label("消息" + (" " + str(count) if count else ""))

    def work(self):
        self.mode = "work"
        self.open()

    def refresh(self, force=False):
        pet = self.pet
        snap, inbox = pet.snapshot, pet.inbox
        n = inbox.item()
        count = len(inbox.rows)
        pos = inbox.rows.index(n) + 1 if n else 0
        sig = (
            n,
            count,
            pos,
            snap.online,
            pet.error,
            pet.opening,
            self.pending,
            self.note,
            pet.can_answer,
        )
        if not n:
            sig += (snap.working, snap.partial, snap.bot_count)
        if self.mode != "work":
            if (
                self.mode in ("thread", "mail")
                and self.mail.back_tab
                and self.signature
                and self.signature[1] == self.mode
            ):
                self.mail.back_tab.set_label("待办 " + str(count) if count else "状态")
            if (
                self.mode == "thread"
                and self.mail.controls
                and self.signature
                and self.signature[1] == "thread"
                and self.signature[3] == self.mail.current
                and not force
            ):
                return
            sig = (None, self.mode, count, self.mail.current)
        if not force and self.signature == sig:
            return
        if self.editor and self.signature:
            prev = self.signature[0]
            self.drafts[(prev.key, prev.version, prev.questions)] = self.editor.draft()
        active = {(row.key, row.version, row.questions) for row in inbox.rows}
        self.drafts = {k: v for k, v in self.drafts.items() if k in active}
        self.signature = sig
        self.editor = None
        self.tab = None
        self.mail.controls = None
        self.mail.back_tab = None
        self.set_accept_focus(False)
        if self.get_child():
            self.get_child().destroy()
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        col.set_margin_start(29)
        col.set_margin_end(29)
        col.set_margin_top(21)
        col.set_margin_bottom(27)
        self.add(col)
        if self.mode != "work":
            self.mail.render(col, button, label)
            col.show_all()
            self.resize(380, 1)
            GLib.idle_add(self.place)
            return
        row = Gtk.Box(spacing=3)
        col.pack_start(row, False, False, 0)
        status = "Needs Me" if n else "工作状态"
        if pet.demo:
            status += " · 演示"
        if not snap.online:
            status = "连接中断"
        elif snap.partial and not n:
            status += " · 同步中"
        label(row, "Orca   /   " + status, "kicker", expand=True)
        if not self.pending:
            self.tab = button(row, "消息", self.mail.show, "tab", "查看消息或发给 Bot")
            self.update_tab()
        if count > 1 and not self.pending:
            button(row, "‹", lambda: self.change(-1), "tiny", "上一项")
            label(row, f"{pos} / {count}", "kicker")
            button(row, "›", lambda: self.change(1), "tiny", "下一项")
        button(row, "×", self.hide, "tiny", "收起提醒")
        if self.note:
            label(col, self.note, "confirmation" if self.note.startswith("已") else "caution", 3)
        if n:
            label(col, n.title or "有一项工作等你确认", "head", 2)
            label(col, n.source, "kicker")
            unique = not any(
                other.key != n.key
                and other.route[0:1] == ("bot",)
                and other.route[2:] == n.route[2:]
                and other.title == n.title
                for other in inbox.rows
            )
            interactive = (
                unique
                and pet.can_answer
                and n.questions
                and all(q.options for q in n.questions)
                and snap.online
                and not self.pending
                and n.key not in self.locked
            )
            if interactive:
                self.editor = Choices(n, self, self.edited)
                self.editor.set_max_content_height(
                    max(115, min(342, pet.workarea(*self.anchor.get_position()).height - 432))
                )
                col.pack_start(self.editor, False, False, 0)
            elif n.question and n.question != n.title:
                label(col, n.question, "body", 3)
            if n.questions and pet.can_answer is False and not self.pending:
                label(col, "暂时连不上 Orca 的答题表单，请到原窗口确认。", "caution", 2)
            if pet.error:
                label(col, pet.error, "body", 2)
            row = Gtk.Box(spacing=8)
            row.set_margin_top(6)
            col.pack_start(row, False, False, 0)
            if self.pending:
                label(row, "正在核对原题和发送结果…", "kicker")
            else:
                if interactive:
                    button(row, "在 Orca 查看 ↗", lambda: pet.visit(n), "link")
                row.pack_start(Gtk.Box(), True, True, 0)
                button(row, "稍后提醒", self.later, hint="10 分钟后再提醒这一项")
                if interactive:
                    self.submit_btn = button(
                        row,
                        "发送",
                        lambda: self.send_answers(n),
                        "primary",
                        "使用 Orca 原生表单发送。必要时会打开该事项。",
                    )
                    self.submit_btn.set_sensitive(False)
                    draft = self.drafts.get((n.key, n.version, n.questions))
                    if draft:
                        self.editor.restore(draft)
                        self.edited()
                else:
                    go = button(
                        row,
                        "打开中…" if pet.opening else "去 Orca 确认  ↗",
                        lambda: pet.visit(n),
                        "primary",
                        "在 Orca 里查看和处理，不会代你提交",
                    )
                    go.set_sensitive(not pet.opening and snap.online)
        else:
            title = (
                "正在连接 Orca"
                if not pet.received
                else "暂时连不上 Orca"
                if not snap.online
                else f"{snap.working} 个任务正在进行"
                if snap.working
                else "正在同步任务"
                if snap.partial
                else "暂时没有待确认的任务"
            )
            label(col, title, "head", 2)
            body = (
                "请确认 Orca 已启动，我会自动重试。"
                if not snap.online
                else "正在检查本机工作区和 Bot。"
                if snap.partial or not pet.received
                else f"已连接 {snap.bot_count} 个本机 Bot，等你确认时会提醒你。"
            )
            label(col, body, "body", 3)
            row = Gtk.Box(spacing=8)
            row.set_margin_top(5)
            col.pack_start(row, False, False, 0)
            button(row, "发消息", self.mail.show, "primary")
            button(row, "刷新状态", pet.reload)
            button(row, "收起", self.hide)
        col.show_all()
        self.resize(380, 1)
        GLib.idle_add(self.place)

    def edited(self):
        if self.editor:
            self.submit_btn.set_sensitive(self.editor.ready())
            GLib.idle_add(self.place)

    def send_answers(self, n):
        if (
            self.pending
            or n.key in self.locked
            or not self.editor
            or not self.editor.ready()
            or n != self.pet.inbox.item()
            or not self.pet.snapshot.online
        ):
            return
        answers = self.editor.answers()
        try:
            native_form.words_for(n, answers)
        except ValueError:
            self.note = "请检查答案长度或到 Orca 查看题目。"
            self.refresh()
            return
        self.note = ""
        self.pending = n.key
        self.refresh()
        if self.pet.demo:
            GLib.timeout_add(400, self.sent, n, "demo")
        else:

            def deliver():
                result = native_form.send(n, answers)
                GLib.idle_add(self.sent, n, result)

            threading.Thread(target=deliver, daemon=True).start()

    def sent(self, n, result):
        self.pending = None
        self.note = {
            "sent": "已发送，Orca 已确认收到。",
            "demo": "已完成演示，没有发送真实回复。",
            "changed": "原题有变化或暂时无法核实，未发送。请刷新确认。",
            "draft": "表单已有草稿或选项未能核实，请在 Orca 查看。",
            "unknown": "尚未收到回执，请到 Orca 核对。不会自动重发。",
            "unavailable": "未能确认提交结果，请在 Orca 核对。不会自动重发。",
        }.get(result, "请在 Orca 核对结果。")
        if result in ("sent", "demo"):
            self.pet.play(JUMP)
            self.pet.completed.add(n.key)
            self.pet.inbox.update(
                [x for x in self.pet.inbox.rows if x.key != n.key], time.monotonic()
            )
        elif result != "changed":
            self.locked.add(n.key)
        self.refresh()
        if self.pet.monitor:
            self.pet.monitor.refresh()
        GLib.timeout_add_seconds(5, self.clear_note, self.note)
        return False

    def clear_note(self, old):
        if old == self.note:
            self.note = ""
            if not self.pet.inbox.rows and self.mode == "work":
                self.hide()
            else:
                self.refresh()
        return False

    def change(self, delta):
        self.pet.error = ""
        self.pet.inbox.cycle(delta)
        self.refresh()

    def later(self):
        inbox = self.pet.inbox
        if inbox.snooze(time.monotonic()):
            for _ in inbox.rows:
                if inbox.next_alert.get(inbox.current) == math.inf:
                    break
                inbox.cycle()
            self.refresh()
        else:
            self.hide()


class SidePet(Overlay):
    """An extra view of the same inbox, one per additional display."""

    def __init__(self, owner, screen):
        super().__init__("GPT娘 · " + (screen.get_model() or "Orca"))
        self.owner = owner
        self.screen = screen
        self.press = None
        self.moved = False
        self.cell = None
        self.connect("draw", self.paint)
        self.connect("delete-event", lambda *_: True)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.BUTTON1_MOTION_MASK
        )
        self.connect("button-press-event", self.down)
        self.connect("button-release-event", self.up)
        self.connect("motion-notify-event", self.drag)
        area = screen.get_workarea()
        w, h = int(owner.scale * 192), int(owner.scale * 208)
        self.set_size_request(w, h)
        self.move(area.x + area.width - w - 24, area.y + area.height - h - 20)
        self.show_all()
        self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "pointer"))

    def paint(self, _, cr):
        return self.owner.paint(self, cr)

    def down(self, _, e):
        if e.button == 3:
            self.owner.card.anchor = self
            self.owner.menu(e)
        elif e.button == 1:
            self.press = (e.x_root, e.y_root, *self.get_position())
            self.moved = False
        return True

    def drag(self, _, e):
        if self.press:
            x0, y0, x, y = self.press
            dx, dy = e.x_root - x0, e.y_root - y0
            if abs(dx) + abs(dy) > 5:
                self.moved = True
                a = self.screen.get_workarea()
                w, h = self.get_size()
                self.move(
                    int(max(a.x, min(x + dx, a.x + a.width - w))),
                    int(max(a.y, min(y + dy, a.y + a.height - h))),
                )
                if self.owner.card.anchor == self:
                    self.owner.card.place()
        return True

    def up(self, _, e):
        if e.button == 1 and self.press:
            self.press = None
            if self.moved:
                self.owner.play(JUMP)
            else:
                self.owner.play(WAVE)
                self.owner.card.at(self)
        return True


class Companion(Overlay):
    def __init__(self, demo=False):
        super().__init__("GPT娘")
        self.demo = demo
        self.can_answer = True if demo else None
        self.probe_due = 0.0
        self.inbox = Inbox()
        self.completed = set()
        self.snapshot = Snapshot(partial=True)
        self.received = self.opening = False
        self.error = ""
        self.monitor = None if demo else Monitor()
        self.stop = threading.Event()
        self.sheet = GdkPixbuf.Pixbuf.new_from_file(str(ROOT / "spritesheet.png"))
        if (self.sheet.get_width(), self.sheet.get_height()) != (
            1536,
            2288,
        ) or not self.sheet.get_has_alpha():
            raise ValueError("需要 1536 × 2288 的透明精灵图")
        prefs = {}
        if not demo:
            try:
                prefs = json.loads(PREFS.read_text())
                if not isinstance(prefs, dict):
                    prefs = {}
            except (ValueError, OSError):
                pass
        self.scale = prefs.get("scale", 1)
        if self.scale not in (0.75, 1, 1.25, 1.5):
            self.scale = 1
        self.track = bool(prefs.get("track", True))
        self.surfaces = {}
        self.skin_key = None
        self.peers = []
        self.press = None
        self.dragging = False
        self.event_row = WAVE
        self.event_start = time.monotonic()
        self.last_row = None
        self.last_cell = None
        self.pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        self.cursor = None
        self.moved = 0
        self.set_size_request(int(192 * self.scale), int(208 * self.scale))
        self.connect("draw", self.paint)
        self.connect("destroy", self.quit)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.BUTTON1_MOTION_MASK
        )
        self.connect("button-press-event", self.down)
        self.connect("button-release-event", self.up)
        self.connect("motion-notify-event", self.drag)
        self.card = Card(self)
        initial = self.reposition(prefs.get("x"), prefs.get("y"))
        self.show_all()
        # X11 can still report the origin until the window manager accepts the move.
        self.rebuild(initial)
        self.load_skin()
        GLib.timeout_add_seconds(2, self.load_skin)
        self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "pointer"))
        self.tick()
        GLib.timeout_add(60, self.tick)
        GLib.timeout_add_seconds(3, self.remind)
        self.get_screen().connect("monitors-changed", lambda *_: GLib.idle_add(self.rebuild))
        if demo:
            self.sample()
        else:
            threading.Thread(target=self.observe, name="orca-status", daemon=True).start()
        self.card.mail.start()

    def observe(self):
        self.monitor.loop(lambda snap: GLib.idle_add(self.accept, snap), self.stop)

    def rebuild(self, target=None):
        x, y = self.reposition(*(target or self.get_position()))
        self.card.anchor = self
        for p in self.peers:
            p.destroy()
        self.peers = []
        d = self.get_display()
        host = d.get_monitor_at_point(x + int(self.scale * 96), y + int(self.scale * 104))
        self.host = host
        for i in range(d.get_n_monitors()):
            m = d.get_monitor(i)
            if m != host:
                self.peers.append(SidePet(self, m))
        self.last_cell = None
        return False

    def load_skin(self):
        try:
            slug = SELECTION.read_text().strip() if SELECTION.is_file() else "default"
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", slug):
                return True
            path = ROOT / "spritesheet.png" if slug == "default" else SKINS / (slug + ".png")
            key = (slug, path.stat().st_mtime_ns)
            if key == self.skin_key:
                return True
            if path.stat().st_size > 20 * 1024 * 1024:
                return True
            sheet = GdkPixbuf.Pixbuf.new_from_file(str(path))
            if (sheet.get_width(), sheet.get_height()) != (1536, 2288) or not sheet.get_has_alpha():
                return True
            self.sheet = sheet
            self.surfaces.clear()
            self.skin_key = key
            self.last_cell = None
            self.play(WAVE)
        except (OSError, ValueError, GLib.Error):
            pass
        return True

    def choose_skin(self, slug):
        SELECTION.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        SELECTION.write_text(slug + "\n")
        self.load_skin()

    def sample(self):
        items = (
            Notice(
                "demo1",
                "研发助手  ·  #12",
                "快速检查已通过",
                "接下来要怎么测试？",
                (),
                questions=(
                    Question(
                        "接下来要怎么测试？", ("运行完整测试，预计 8 分钟", "先看改动，再决定"), 0
                    ),
                ),
            ),
            Notice("demo2", "设计助手  ·  #28", "请确认界面方案", "你更喜欢浅色还是深色？", ()),
        )
        self.accept(Snapshot(notices=items, working=2, bot_count=2))

    def workarea(self, x=None, y=None):
        display = self.get_display()
        screen = (
            (display.get_primary_monitor() or display.get_monitor(0))
            if x is None
            else display.get_monitor_at_point(x, y)
        )
        return screen.get_workarea()

    def reposition(self, x=None, y=None):
        w, h = int(192 * self.scale), int(208 * self.scale)
        if type(x) is not int or type(y) is not int:
            a = self.workarea()
            x, y = a.x + a.width - w - 24, a.y + a.height - h - 20
        a = self.workarea(x + w // 2, y + h // 2)
        x = int(max(a.x, min(x, a.x + a.width - w)))
        y = int(max(a.y, min(y, a.y + a.height - h)))
        self.move(x, y)
        if self.card.get_visible():
            GLib.idle_add(self.card.place)
        return x, y

    def save(self):
        if self.demo:
            return
        x, y = self.get_position()
        try:
            PREFS.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            PREFS.write_text(json.dumps(dict(x=x, y=y, track=self.track, scale=self.scale)))
        except OSError:
            pass

    def surface(self, cell):
        if cell not in self.surfaces:
            r, c = cell
            pix = self.sheet.new_subpixbuf(c * 192, r * 208, 192, 208)
            if self.scale != 1:
                pix = pix.scale_simple(
                    int(192 * self.scale), int(208 * self.scale), GdkPixbuf.InterpType.BILINEAR
                )
            self.surfaces[cell] = Gdk.cairo_surface_create_from_pixbuf(pix, 1, None)
        return self.surfaces[cell]

    def play(self, row):
        self.event_row = row
        self.event_start = time.monotonic()
        self.last_row = None

    def wave(self):
        self.play(WAVE)

    def at_pointer(self):
        _, mx, my = self.pointer.get_position()
        m = self.get_display().get_monitor_at_point(mx, my)
        return next((p for p in self.peers if p.screen == m), self)

    def probe_result(self, connected):
        self.can_answer = connected
        if self.card.get_visible():
            self.card.refresh()
        return False

    def probe_form(self):
        GLib.idle_add(self.probe_result, native_form.accessible())

    def accept(self, snap):
        old = self.snapshot
        self.snapshot = snap
        now = time.monotonic()
        if not self.demo and now >= self.probe_due and any(n.questions for n in snap.notices):
            self.probe_due = now + 30
            threading.Thread(target=self.probe_form, daemon=True, name="orca-form").start()
        keep = (
            self.inbox.current
            if self.card.get_visible() and (self.card.editing() or self.card.pending)
            else None
        )
        fresh = self.inbox.update(
            [n for n in snap.notices if n.key not in self.completed], now, snap.online
        )
        if keep and any(n.key == keep for n in self.inbox.rows):
            self.inbox.current = keep
        if fresh:
            self.error = ""
            self.play(WAVE)
            if not self.card.get_visible():
                self.card.anchor = self.at_pointer()
                self.card.mode = "work"
            elif self.card.mode == "alert":
                self.card.mode = "work"
            if self.dragging:
                self.restore_card = True
            else:
                self.card.open()
        elif self.received and snap.online and old.online and not self.inbox.rows:
            if snap.failed > old.failed:
                self.play(FAIL)
            elif snap.done > old.done and snap.working < old.working:
                self.play(JUMP)
                GLib.timeout_add(900, self.after_work)
        if (
            snap.online
            and old.notices
            and not self.inbox.rows
            and self.card.get_visible()
            and self.card.mode == "work"
            and not self.card.pending
            and not self.card.note
        ):
            self.card.hide()
        self.received = True
        if self.card.get_visible():
            self.card.refresh()
        self.last_cell = None
        return False

    def after_work(self):
        if not self.inbox.rows and not self.dragging:
            self.play(REVIEW)
        return False

    def remind(self):
        if self.card.pending or (self.card.get_visible() and self.card.editing()):
            return True
        if self.inbox.update(self.inbox.rows, time.monotonic(), self.snapshot.online):
            self.play(WAVE)
            if not self.card.get_visible():
                self.card.anchor = self.at_pointer()
                self.card.work()
            else:
                self.card.open()
        return True

    def tick(self):
        now = time.monotonic()
        x, y = self.get_position()
        _, mx, my = self.pointer.get_position()
        if self.peers:
            monitor = self.get_display().get_monitor_at_point(mx, my)
            for peer in self.peers:
                if peer.screen == monitor:
                    x, y = peer.get_position()
                    break
        if self.cursor != (mx, my):
            if self.cursor:
                self.moved = now
            self.cursor = (mx, my)
        dx, dy = mx - x - 96 * self.scale, my - y - 83 * self.scale
        elapsed = (now - self.event_start) * 1000
        if self.dragging:
            row = self.direction
        elif self.event_row is not None and elapsed < sum(FRAME_MS[self.event_row]):
            row = self.event_row
        elif (
            self.track
            and now - self.moved < 1.45
            and math.hypot(dx, dy) < 650
            and not self.card.get_visible()
        ):
            row = -1
        elif self.inbox.rows and self.snapshot.online:
            row = ASK
        elif self.snapshot.online and self.snapshot.working:
            row = WORK
        else:
            row = IDLE
        if row != self.last_row:
            self.last_row = row
            self.started = now
        cell = gaze(dx, dy) if row == -1 else frame(row, int((now - self.started) * 1000))
        if cell != self.last_cell:
            self.last_cell = cell
            surf = self.surface(cell)
            region = Gdk.cairo_region_create_from_surface(surf)
            if self.inbox.rows or self.card.mail.unread:
                region.union(
                    cairo.RectangleInt(int(self.scale * 133), int(self.scale * 27), 32, 32)
                )
            for win in [self, *self.peers]:
                win.get_window().input_shape_combine_region(region, 0, 0)
                if not self.get_screen().is_composited():
                    win.get_window().shape_combine_region(region, 0, 0)
                win.queue_draw()
        return True

    def paint(self, _, cr):
        clear(cr)
        cr.set_source_surface(self.surface(self.last_cell or (0, 0)), 0, 0)
        cr.paint()
        n = len(self.inbox.rows) + len(self.card.mail.unread)
        if n:
            x, y = 149 * self.scale, 43 * self.scale
            cr.arc(x, y, 12.5, 0, math.tau)
            cr.set_source_rgb(0.11, 0.11, 0.12)
            cr.fill_preserve()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.8)
            cr.stroke()
            cr.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(12 if n < 10 else 10)
            txt = str(n) if n < 100 else "99+"
            left, top, w, h, _, _ = cr.text_extents(txt)
            cr.move_to(x - w / 2 - left, y - h / 2 - top)
            cr.show_text(txt)
        return False

    def down(self, _, e):
        if e.button == 3:
            self.card.anchor = self
            self.menu(e)
            return True
        if e.button == 1:
            if e.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
                self.press = None
                self.card.hide()
                self.play(JUMP)
                return True
            self.press = (int(e.x_root), int(e.y_root), *self.get_position())
        return True

    def drag(self, _, e):
        if self.press:
            sx, sy, x, y = self.press
            dx, dy = int(e.x_root) - sx, int(e.y_root) - sy
            if not self.dragging and abs(dx) + abs(dy) < 5:
                return True
            if not self.dragging:
                self.direction = LEFT if dx < 0 else RIGHT
                self.restore_card = self.card.get_visible()
                self.card.hide()
            self.dragging = True
            prev = self.get_position()[0]
            if abs(x + dx - prev) > 2:
                self.direction = RIGHT if x + dx > prev else LEFT
            self.reposition(x + dx, y + dy)
        return True

    def up(self, _, e):
        if e.button != 1 or self.press is None:
            return False
        self.press = None
        if self.dragging:
            self.dragging = False
            x, y = self.get_position()
            if (
                self.get_display().get_monitor_at_point(
                    x + int(96 * self.scale), y + int(104 * self.scale)
                )
                != self.host
            ):
                self.rebuild()
            if self.restore_card:
                self.card.open()
            self.save()
            self.play(JUMP)
        else:
            self.play(WAVE)
            self.card.at(self)
        return True

    def menu(self, event):
        menu = Gtk.Menu()

        def add(text, handler):
            item = Gtk.MenuItem.new_with_label(text)
            item.connect("activate", lambda *_: handler())
            menu.append(item)

        def divider():
            menu.append(Gtk.SeparatorMenuItem())

        add("查看待确认事项" if self.inbox.rows else "查看 Orca 状态", self.card.work)
        add("消息  ·  发给 Bot", self.card.mail.show)
        add("刷新状态", self.reload)
        muted = self.inbox.mute_until > time.monotonic()
        add("恢复提醒" if muted else "暂停弹窗  30 分钟", self.mute)
        divider()
        add("关闭视线跟随" if self.track else "开启视线跟随", self.toggle_track)
        skins = Gtk.MenuItem.new_with_label("切换形象")
        pick = Gtk.Menu()
        options = ["default"] + [
            p.stem
            for p in sorted(SKINS.glob("*.png"))
            if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", p.stem) and p.stem != "default"
        ]
        for slug in options:
            mark = "✓  " if self.skin_key and self.skin_key[0] == slug else "     "
            opt = Gtk.MenuItem.new_with_label(mark + ("GPT娘" if slug == "default" else slug))
            opt.connect("activate", lambda _, s=slug: self.choose_skin(s))
            pick.append(opt)
        skins.set_submenu(pick)
        menu.append(skins)
        sizes = Gtk.MenuItem.new_with_label("角色大小")
        sub = Gtk.Menu()
        for value in (0.75, 1, 1.25, 1.5):
            opt = Gtk.MenuItem.new_with_label(
                ("✓  " if self.scale == value else "     ") + f"{int(100 * value)}%"
            )
            opt.connect("activate", lambda _, v=value: self.set_scale(v))
            sub.append(opt)
        sizes.set_submenu(sub)
        menu.append(sizes)
        add(
            "回到右下角",
            lambda: (self.rebuild(self.reposition()), GLib.idle_add(self.save)),
        )
        divider()
        add("退出 GPT娘", self.quit)
        menu.show_all()
        self.context = menu
        menu.popup_at_pointer(event)

    def set_scale(self, value):
        x, y = self.get_position()
        old = self.scale
        self.scale = value
        self.surfaces.clear()
        self.last_cell = None
        w, h = int(value * 192), int(value * 208)
        self.set_size_request(w, h)
        self.resize(w, h)
        self.rebuild((round(x + 96 * (old - value)), round(y + 208 * (old - value))))
        self.tick()
        GLib.idle_add(self.save)

    def toggle_track(self):
        self.track = not self.track
        self.save()

    def mute(self):
        now = time.monotonic()
        self.inbox.mute_until = 0 if self.inbox.mute_until > now else now + 1800
        if self.inbox.mute_until:
            self.card.hide()
        else:
            self.remind()

    def reload(self):
        if self.monitor:
            self.monitor.refresh()
            self.card.mail.queued.set()
        self.play(REVIEW)

    def visit(self, notice):
        if self.demo:
            self.card.hide()
            self.play(JUMP)
            return
        if self.opening or notice != self.inbox.item() or not self.snapshot.online:
            return
        self.opening = True
        self.card.refresh()

        def worker():
            try:
                result = navigate(notice)
            except Exception:
                result = False
            GLib.idle_add(self.visit_result, notice, result)

        threading.Thread(target=worker, daemon=True).start()

    def visit_result(self, notice, result):
        self.opening = False
        if self.inbox.item() == notice:
            if result:
                self.card.hide()
                self.error = ""
                GLib.timeout_add_seconds(5, self.reload)
            else:
                self.error = "打开失败，请在 Orca 中查看该任务。"
        if self.card.get_visible():
            self.card.refresh()
        return False

    def quit(self, *_):
        self.stop.set()
        Gtk.main_quit()
        return False


def main():
    parser = argparse.ArgumentParser(description="Orca · GPT娘")
    parser.add_argument("--demo", action="store_true", help="只用演示任务，不连接 Orca")
    args = parser.parse_args()
    if not args.demo:
        lock = (Path(GLib.get_user_runtime_dir()) / "orca-gpt-pet.lock").open("a+")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            pid = lock.read().strip()
            if pid.isdecimal() and int(pid) > 1:
                try:
                    if (
                        str(Path(__file__).resolve()).encode()
                        in Path(f"/proc/{pid}/cmdline").read_bytes()
                    ):
                        os.kill(int(pid), signal.SIGUSR1)
                except OSError:
                    pass
            return
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
    css = Gtk.CssProvider()
    css.load_from_data(CSS + STYLE)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    pet = Companion(args.demo)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, pet.card.open)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, pet.quit)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, pet.quit)
    Gtk.main()


if __name__ == "__main__":
    main()

"""Quick access to local Bot chats. All state lives in the desktop process."""

import threading
import time

from gi.repository import GLib, Gtk, Pango

import messenger

STYLE = b"""
.companion button.chat {padding:9px 11px; border-radius:12px; background-color:#f6f6f8;}
.companion button.chat:hover {background-color:#efedf8;}
.companion button.chat label.subject {font-size:13px; font-weight:600;}
.companion button.chat label.summary {font-size:12px; font-weight:400; color:#676773;}
.companion button.tab {padding:4px 9px; background:#f1eff9;}
.companion button.tab:hover {background:#e5def9;}
.companion button.tab label {font-size:12px; color:#594885; font-weight:600;}
.companion label.byline {font-size:12px; color:#6b5a97; font-weight:600;}
"""


def worker(operation, callback, failure):
    def perform():
        try:
            result = operation()
        except Exception:
            result = failure
        GLib.idle_add(callback, result)

    threading.Thread(target=perform, daemon=True).start()


def scroll(content, height):
    pane = Gtk.ScrolledWindow()
    pane.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    pane.set_propagate_natural_height(True)
    pane.set_max_content_height(height)
    pane.set_min_content_height(50)
    pane.set_shadow_type(Gtk.ShadowType.NONE)
    pane.add(content)
    return pane


def title_text(value, style):
    text = Gtk.Label(label=value, xalign=0)
    text.set_ellipsize(Pango.EllipsizeMode.END)
    text.set_max_width_chars(26)
    text.get_style_context().add_class(style)
    return text


class Mail:
    def __init__(self, card):
        self.card = card
        self.pet = card.pet
        self.chats = {}
        self.unread = set()
        self.ready = False
        self.failed = False
        self.drafts = {}
        self.pending = set()
        self.notes = {}
        self.current = None
        self.stamp = 0
        self.queued = threading.Event()
        self.loaded = {}
        self.held = {}
        self.controls = None
        self.since = int(time.time() * 1000)
        self.query = ""
        self.back_tab = None

    def start(self):
        if self.pet.demo:
            self.update(
                (
                    messenger.Chat(
                        "demo-a",
                        "studio",
                        "设计助手",
                        "主对话",
                        "两版图标已排好，随时可以预览。",
                        2,
                        True,
                    ),
                    messenger.Chat(
                        "demo-b",
                        "dev",
                        "研发助手",
                        "发布检查",
                        "单元测试通过了，还需要检查打包结果。",
                        1,
                        False,
                    ),
                    messenger.Chat(
                        "demo-c",
                        "studio",
                        "设计助手",
                        "欢迎页插图",
                        "背景已经改成了浅紫色。",
                        0,
                        False,
                    ),
                )
            )
        else:
            threading.Thread(target=self.watch, daemon=True, name="chat-status").start()

    def watch(self):
        while not self.pet.stop.is_set():
            self.queued.clear()
            try:
                result = messenger.read_chats()
            except Exception:
                result = None
            GLib.idle_add(self.update, result)
            self.queued.wait(14 if result is not None else 30)

    def update(self, chats):
        old = self.chats
        previous = self.failed
        self.failed = chats is None
        incoming = []
        card = self.card
        if not self.failed:
            self.chats = {c.sid: c for c in chats}
            self.unread.intersection_update(self.chats)
            for c in chats:
                prior = old.get(c.sid)
                if not prior or prior.preview != c.preview:
                    self.loaded.pop(c.sid, None)
                changed = (
                    prior is not None and prior.preview != c.preview and c.updated >= prior.updated
                )
                first_reply = prior is None and c.updated > self.since
                if self.ready and c.preview and (changed or first_reply):
                    incoming.append(c.sid)
                    if not (card.get_visible() and card.mode == "thread" and self.current == c.sid):
                        self.unread.add(c.sid)
            self.ready = True
        self.pet.last_cell = None
        if incoming and self.unread:
            self.pet.wave()
            if (
                not card.get_visible()
                and not self.pet.inbox.rows
                and not self.pet.dragging
                and time.monotonic() >= self.pet.inbox.mute_until
            ):
                self.stamp += 1
                card.anchor = self.pet.at_pointer()
                card.mode = "alert"
                card.open()
                GLib.timeout_add_seconds(9, self.fade, self.stamp)
                return False
        if card.get_visible() and (previous != self.failed or self.chats != old):
            if card.mode == "thread" and self.controls:
                self.update_thread()
            elif card.mode in ("mail", "alert") and not (card.mode == "mail" and self.query):
                card.refresh(force=True)
            elif card.mode == "work":
                card.update_tab()
        return False

    def fade(self, stamp):
        if stamp == self.stamp and self.card.mode == "alert":
            self.card.hide()
            self.card.mode = "work"
        return False

    def change(self, mode, sid=None):
        self.stamp += 1
        self.current = sid
        self.card.mode = mode
        if sid:
            self.unread.discard(sid)
        self.pet.last_cell = None
        self.card.open()

    def show(self):
        if self.card.mode != "thread":
            self.query = ""
        self.change("mail")
        self.queued.set()

    def render(self, col, button, label):
        card = self.card
        self.controls = None
        head = Gtk.Box(spacing=5)
        col.pack_start(head, False, False, 0)
        thread = card.mode == "thread"
        if card.mode != "alert":
            button(head, "‹", self.show if thread else lambda: self.change("work"), "tiny", "返回")
        title = "Orca   /   " + ("新消息" if card.mode == "alert" else "消息")
        if self.pet.demo:
            title += " · 演示"
        label(head, title, "kicker", expand=True)
        if card.mode != "alert":
            n = len(self.pet.inbox.rows)
            self.back_tab = button(
                head, ("待办 " + str(n)) if n else "状态", lambda: self.change("work"), "tab"
            )
        button(head, "×", card.hide, "tiny", "收起")
        if card.mode == "alert":
            label(col, f"{len(self.unread)} 个对话有新回复", "head")
            row = Gtk.Box(spacing=8)
            col.pack_start(row, False, False, 0)
            button(row, "查看消息", self.show, "primary")
            return
        if thread and self.current in self.chats:
            self.thread(col, button, label)
            return
        if self.failed:
            label(col, "暂时无法同步，请确认 Orca 已启动。", "caution", 2)
        elif thread:
            label(col, "该会话已关闭，请重新选择。", "caution", 2)
        if not self.chats:
            if not self.failed:
                label(
                    col,
                    "暂时没有可用的本机 Bot 对话" if self.ready else "正在加载本机对话…",
                    "head",
                    2,
                )
        else:
            label(col, "选一个对话发消息", "head")
            items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            if len(self.chats) > 5 or self.query:
                entry = Gtk.SearchEntry()
                entry.set_placeholder_text("搜索 Bot 或对话")
                entry.get_style_context().add_class("response")
                entry.connect("button-press-event", lambda *_: self.focus(entry))
                entry.set_text(self.query)
                col.pack_start(entry, False, False, 0)

                def filter_rows(widget):
                    self.query = widget.get_text().strip().casefold()
                    for row in items.get_children():
                        row.set_visible(self.query in row.get_tooltip_text().casefold())

                entry.connect("changed", filter_rows)
                GLib.idle_add(filter_rows, entry)
            for c in sorted(
                self.chats.values(), key=lambda c: (c.sid not in self.unread, -c.updated)
            ):
                item = Gtk.Button()
                item.set_can_focus(False)
                item.get_style_context().add_class("chat")
                title = c.name + "   ·   " + ("主对话" if c.home else c.title or "对话")
                item.set_tooltip_text(title + "   ·   " + c.sid[:8])
                body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                body.pack_start(
                    title_text(("●  " if c.sid in self.unread else "") + title, "subject"),
                    False,
                    False,
                    0,
                )
                summary = (
                    "草稿  " + self.drafts[c.sid]
                    if self.drafts.get(c.sid)
                    else c.preview or "发送第一条消息"
                )
                body.pack_start(title_text(" ".join(summary.split()), "summary"), False, False, 0)
                item.add(body)
                item.connect("clicked", lambda _, sid=c.sid: self.change("thread", sid))
                items.pack_start(item, False, False, 0)
            col.pack_start(scroll(items, 280), False, False, 0)
        row = Gtk.Box(spacing=8)
        col.pack_start(row, False, False, 0)
        button(row, "刷新", self.show, "link")
        row.pack_start(Gtk.Box(), True, True, 0)
        if self.unread:
            button(row, "全部标为已读", self.seen, "link", "仅清除桌宠的未读标记")

    def seen(self):
        self.unread.clear()
        self.pet.last_cell = None
        self.card.refresh(force=True)

    def thread(self, col, button, label):
        sid = self.current
        c = self.chats[sid]
        label(col, c.name, "head", 2)
        label(col, ("主对话" if c.home else c.title or "对话") + "   ·   " + sid[:8], "byline", 2)
        text = Gtk.Label(xalign=0, yalign=0)
        text.set_line_wrap(True)
        text.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        text.set_max_width_chars(30)
        text.set_selectable(True)
        text.get_style_context().add_class("body")
        text.set_margin_bottom(6)
        col.pack_start(scroll(text, 175), False, False, 0)
        row = Gtk.Box(spacing=5)
        col.pack_start(row, False, False, 0)
        button(row, "在 Orca 查看 ↗", lambda: self.visit(c), "link")
        row.pack_start(Gtk.Box(), True, True, 0)
        button(row, "查看最新回复", lambda: self.read(c), "link")
        entry = Gtk.Entry()
        entry.get_style_context().add_class("response")
        entry.set_max_length(2000)
        entry.set_placeholder_text("发给 " + c.name + "…")
        entry.set_text(self.drafts.get(sid, ""))
        entry.connect("button-press-event", lambda *_: self.focus(entry))
        entry.connect("changed", lambda *_: self.edited(sid, entry))
        col.pack_start(entry, False, False, 0)
        row = Gtk.Box(spacing=6)
        row.set_margin_top(3)
        col.pack_start(row, False, False, 0)
        status = label(row, "", "kicker", 3, expand=True)
        send = button(
            row, "发送消息", lambda: self.send(c, entry), "primary", "发送到上方显示的 Bot 对话"
        )
        self.controls = (text, entry, status, send, c)
        self.update_thread()

    def focus(self, entry):
        self.card.set_accept_focus(True)
        self.card.get_window().focus(Gtk.get_current_event_time())
        entry.grab_focus()
        return False

    def edited(self, sid, entry):
        self.drafts[sid] = entry.get_text()
        if sid not in self.pending:
            self.notes.pop(sid, None)
        self.update_thread()

    def update_thread(self):
        if self.card.mode != "thread" or not self.controls:
            return
        text, entry, status, send, old = self.controls
        sid = old.sid
        c = self.chats.get(sid)
        available = bool(
            c
            and c.bot == old.bot
            and c.name == old.name
            and c.title == old.title
            and not self.failed
        )
        preview = self.loaded.get(sid) or (c.preview if available else "") or "尚无回复"
        if text.get_text() != preview:
            text.set_text(preview)
        note = self.notes.get(sid, "")
        if not available:
            note = "会话已变化或离线，请返回刷新"
        status.set_text(note)
        entry.set_sensitive(sid not in self.pending)
        send.set_sensitive(
            available
            and sid not in self.pending
            and bool(entry.get_text().strip())
            and entry.get_text().strip() != self.held.get(sid)
        )

    def read(self, c):
        if self.pet.demo:
            return
        sid = c.sid
        original = self.chats.get(sid)

        def done(reply):
            if reply and self.chats.get(sid) == original:
                self.loaded[sid] = reply
            elif not reply:
                self.notes[sid] = "无法读取，请在 Orca 查看"
            self.update_thread()

        worker(lambda: messenger.read_reply(c), done, "")

    def visit(self, c):
        if self.pet.demo:
            self.card.hide()
            return

        def done(ok):
            if self.current != c.sid or self.card.mode != "thread":
                return
            if ok:
                self.card.hide()
            else:
                self.notes[c.sid] = "打开失败，请在 Orca 中查看"
                self.update_thread()

        worker(lambda: messenger.open_chat(c), done, False)

    def send(self, c, entry):
        sid = c.sid
        body = entry.get_text().strip()
        if (
            self.card.mode != "thread"
            or self.current != sid
            or not body
            or not self.controls
            or not self.controls[3].get_sensitive()
            or sid in self.pending
        ):
            return
        self.pending.add(sid)
        self.notes[sid] = "正在发送…"
        self.update_thread()

        def done(result):
            self.pending.discard(sid)
            if result in ("accepted", "demo"):
                self.drafts.pop(sid, None)
                self.held.pop(sid, None)
                if self.card.mode == "thread" and self.current == sid and self.controls:
                    self.controls[1].set_text("")
                self.queued.set()
            elif result == "unknown":
                self.held[sid] = body
            self.notes[sid] = {
                "demo": "演示完成，未发送真实消息",
                "accepted": "Orca 已接收，等待回复",
                "changed": "会话有变化，未发送",
                "invalid": "内容或会话无效，未发送",
                "unknown": "结果未确认，请在 Orca 核对",
            }.get(result, "请在 Orca 核对")
            self.update_thread()
            return False

        if self.pet.demo:
            GLib.timeout_add(400, done, "demo")
        else:
            worker(lambda: messenger.send_message(c, body), done, "unknown")

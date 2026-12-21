"""Native, per-notice choice editor. Selecting a row never submits anything."""

from gi.repository import Gtk, Pango

STYLE = b"""
.companion button.choice { border-radius:11px; background:#f5f5f6; padding:8px 10px;
   border:1px solid transparent; min-height:21px; }
.companion button.choice:hover {background:#ededee;}
.companion button.choice.chosen {background:#f2effc; border:1px solid #9883d2;}
.companion button.choice label {font-weight:400; color:#222228;}
.companion button.choice label.number {color:#655093; font-weight:600;}
.companion entry.response {
  box-shadow:none; background:white; border:1px solid #ceced4; border-radius:10px;
  min-height:33px; padding:2px 9px; color:#17171a; font-size:13px; caret-color:#292929;
}
.companion entry.response:focus {border-color:#8171b5;}
.companion button.link {padding:6px; background:transparent;}
.companion button.link:hover {background:#f1f1f4;}
.companion button.link label {font-size:12px; color:#686872;}
.companion label.confirmation {color:#357154;font-weight:600;}
.companion label.caution {color:#9c462e;}
.companion scrolledwindow {border:none;background:transparent;}
"""


def wrap(text):
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(29)
    label.set_selectable(False)
    return label


class SinglePrompt(Gtk.Box):
    def __init__(self, prompt, number, total, card, updated):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.prompt = prompt
        self.card = card
        self.updated = updated
        self.buttons = []
        self.picks = set()
        self.other = False
        prefix = (str(number) + " / " + str(total) + "  " if total > 1 else "") + (
            "可多选  ·  " if prompt.multi else ""
        )
        question = wrap(prefix + prompt.prompt)
        question.set_margin_bottom(4)
        question.set_margin_top(3)
        self.pack_start(question, False, False, 0)
        for idx, option in enumerate((*prompt.options, "其他…")):
            b = Gtk.Button()
            b.set_can_focus(False)
            b.get_style_context().add_class("choice")
            row = Gtk.Box(spacing=8)
            number = Gtk.Label(label=str(idx + 1))
            number.set_width_chars(2)
            number.get_style_context().add_class("number")
            row.pack_start(number, False, False, 0)
            text = option + ("  ·  推荐" if prompt.recommended == idx else "")
            if idx < len(prompt.details) and prompt.details[idx]:
                text += "\n" + prompt.details[idx]
            row.pack_start(wrap(text), True, True, 0)
            b.add(row)
            b.connect("clicked", self.choose, idx)
            self.pack_start(b, False, False, 0)
            self.buttons.append((b, number))
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("输入你的回答")
        self.entry.set_max_length(2000)
        self.entry.set_no_show_all(True)
        self.entry.get_style_context().add_class("response")
        self.entry.connect("changed", lambda *_: updated())
        self.entry.connect("button-press-event", lambda *_: self.focus_editor())
        self.pack_start(self.entry, False, False, 0)

    def focus_editor(self):
        self.card.set_accept_focus(True)
        if self.card.get_window():
            self.card.get_window().focus(Gtk.get_current_event_time())
        self.entry.grab_focus()
        return False

    def choose(self, button, idx):
        if idx == len(self.prompt.options):
            self.other = not self.other if self.prompt.multi else True
            if not self.prompt.multi:
                self.picks.clear()
        elif self.prompt.multi:
            self.picks.symmetric_difference_update({idx})
        else:
            self.other = False
            self.picks = {idx}
        self.render_selection()
        if self.other:
            self.focus_editor()
        self.updated()

    def render_selection(self):
        for i, (btn, label) in enumerate(self.buttons):
            selected = i in self.picks or (i == len(self.prompt.options) and self.other)
            label.set_text("✓" if selected else str(i + 1))
            style = btn.get_style_context()
            if selected:
                style.add_class("chosen")
            else:
                style.remove_class("chosen")
        self.entry.set_visible(self.other)

    def answer(self):
        return sorted(self.picks), self.entry.get_text().strip() if self.other else ""

    def ready(self):
        picks, extra = self.answer()
        return (bool(picks) or bool(extra)) and (not self.other or bool(extra) or self.prompt.multi)


class Choices(Gtk.ScrolledWindow):
    def __init__(self, n, card, updated):
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_propagate_natural_height(True)
        self.set_max_content_height(342)
        self.set_min_content_height(50)
        self.set_shadow_type(Gtk.ShadowType.NONE)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.sections = []
        for i, q in enumerate(n.questions):
            section = SinglePrompt(q, i + 1, len(n.questions), card, updated)
            content.pack_start(section, False, False, 0)
            self.sections.append(section)
        self.add(content)

    def ready(self):
        return all(s.ready() for s in self.sections)

    def answers(self):
        return [s.answer() for s in self.sections]

    def draft(self):
        return [(s.picks.copy(), s.other, s.entry.get_text()) for s in self.sections]

    def restore(self, draft):
        for s, (picks, other, text) in zip(self.sections, draft):
            s.picks, s.other = picks.copy(), other
            s.entry.set_text(text)
            s.render_selection()

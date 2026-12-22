"""In-memory form, controls and receipts. No desktop session or subprocess required."""

import importlib.util
import unittest
from dataclasses import replace
from unittest.mock import Mock, call, patch

import native_form as form
from orca_state import Notice, Question


def node(role, label="", *children, tag=""):
    obj = Mock()
    obj.get_role_name.return_value = role
    obj.get_name.return_value = label
    obj.get_attributes.return_value = {"tag": tag}
    obj.get_parent.return_value = None
    obj.get_child_count.return_value = len(children)
    obj.get_child_at_index.side_effect = children.__getitem__
    for child in children:
        child.get_parent.return_value = obj
    return obj


def button(index, label):
    return node("push button", label, node("static", str(index)), node("static", label))


class NativeFormTest(unittest.TestCase):
    def setUp(self):
        for guard in [
            patch.object(form.subprocess, "run", side_effect=AssertionError("No CLI")),
            patch.object(form.Desktop, "__init__", side_effect=AssertionError("No desktop")),
            patch.object(form.time, "sleep"),
        ]:
            guard.start()
            self.addCleanup(guard.stop)
        self.q = Question("选什么颜色？", ("红色", "蓝色"))
        self.n = Notice(
            "test",
            "示例助手",
            "彩纸",
            self.q.prompt,
            ("bot", "demo_bot", "5"),
            questions=(self.q,),
            version=2,
            uid="demo_item",
            event_id="e1",
        )
        self.options = [button(i, s) for i, s in enumerate(self.q.options, 1)]
        self.entry = node("entry", tag="textarea")
        self.entry.get_interfaces.return_value = ["Text", "EditableText"]
        self.entry.get_text.return_value = ""

        def write(text):
            self.entry.get_text.return_value = text
            return True

        self.entry.set_text_contents.side_effect = write
        self.other = node("push button", "发送答案")
        self.send = node("push button", "Send")
        self.buttons = [*self.options, self.other, self.send]
        self.ui = Mock(spec=form.Desktop)
        self.ui.attempted = False
        self.ui.get.return_value = self.options, self.entry, self.buttons
        self.ui.checked.return_value = False
        self.ui.enabled.return_value = True
        self.ui.read.side_effect = lambda entry: entry.get_text(0, -1)
        self.ui.fill.side_effect = lambda *args: form.Desktop.fill(self.ui, *args)
        self.fresh = Mock(return_value=True)
        self.verified = Mock(return_value=True)

    def root(self, *extra):
        group = node("panel", self.q.prompt, *self.buttons, self.entry, *extra)
        article = node("section", "", group, tag="article")
        return node("section", "", node("heading", "#5 彩纸"), article, tag="fieldset")

    def submit(self, answers):
        return form.submit(self.n, answers, self.ui, self.fresh, self.verified)

    def deliver(self):
        with patch.object(form, "Desktop", return_value=self.ui):
            return form.deliver(self.n, [([1], "")], self.fresh, self.verified)

    def test_wait_for_document_after_frame(self):
        frame = node("frame")
        root = node("application", "", frame)
        doc = node("document web", "", node("section"))

        def load(_delay):
            frame.get_child_count.return_value = 1
            frame.get_child_at_index.side_effect = [doc].__getitem__

        form.wait_document(root, load)
        frame.get_attributes.assert_called_once()
        frame.get_relation_set.assert_called_once()

    def test_frame_without_document_is_not_ready(self):
        with self.assertRaisesRegex(ValueError, "missing web document"):
            form.wait_document(node("application", "", node("frame")), Mock())
        with patch.object(form, "Desktop", side_effect=ValueError("no document")):
            result = form.deliver(self.n, [([1], "")], self.fresh, self.verified)
        self.assertEqual(result, "no_form")
        self.verified.assert_not_called()

    def test_transient_partial_form_waits_for_all_controls(self):
        self.ui.glib = Mock(Error=RuntimeError)
        self.ui.root = self.root()
        self.ui.lookup.side_effect = lambda n, q: form.Desktop.lookup(self.ui, n, q)
        ready = self.options, self.entry, self.buttons
        with patch.object(form, "find_form", side_effect=[ValueError("partial"), ready]):
            self.assertEqual(form.Desktop.get(self.ui, self.n, self.q), ready)
        self.ui.pump.assert_called_once()
        self.ui.press.assert_not_called()

    def test_missing_controls_before_click_are_not_sent(self):
        self.ui.get.side_effect = ValueError("missing form")
        self.assertEqual(self.deliver(), "not_sent")
        self.ui.press.assert_not_called()
        self.verified.assert_not_called()

    def test_existing_text_is_a_draft(self):
        self.ui.fill.side_effect = form.ExistingDraft("existing draft")
        self.assertEqual(self.deliver(), "draft")
        self.ui.press.assert_not_called()
        self.verified.assert_not_called()

    def test_click_transport_error_only_checks_receipts(self):
        press = form.Desktop.press
        self.ui.press.side_effect = lambda b: press(self.ui, b)
        target = self.options[1]
        target.get_n_actions.return_value = 1
        target.get_action_name.return_value = "press"
        target.do_action.side_effect = RuntimeError("connection lost")
        self.verified.side_effect = [False, False, False, True]
        self.assertEqual(self.deliver(), "sent")
        target.do_action.assert_called_once_with(0)
        self.assertEqual(self.verified.call_count, 4)

    def test_disabled_button_does_not_count_as_submission(self):
        press = form.Desktop.press
        self.ui.press.side_effect = lambda b: press(self.ui, b)
        self.ui.enabled.return_value = False
        self.assertEqual(self.deliver(), "not_sent")
        self.options[1].do_action.assert_not_called()
        self.verified.assert_not_called()

    def test_lost_child_checks_receipt_without_restarting(self):
        for found, expected in [(True, "sent"), (False, "unknown")]:
            error = form.subprocess.TimeoutExpired("helper", 42)
            with patch.object(form.subprocess, "run", side_effect=error) as run:
                with patch("receipt.verified", return_value=found) as check:
                    self.assertEqual(form.send(self.n, [([1], "")]), expected)
                check.assert_called_once_with(self.n, "蓝色")
                run.assert_called_once()

    def test_single_choice(self):
        self.assertEqual(self.submit([([1], "")]), "sent")
        self.ui.press.assert_called_once_with(self.options[1])
        self.entry.set_text_contents.assert_not_called()
        self.verified.assert_called_once_with(self.n, "蓝色")

    def test_other(self):
        self.assertEqual(self.submit([([], "  绿色  ")]), "sent")
        self.entry.set_text_contents.assert_called_once_with("绿色")
        self.ui.press.assert_called_once_with(self.other)
        self.verified.assert_called_once_with(self.n, "绿色")

    def test_chromium_other_uses_one_drop_and_reads_back(self):
        self.ui.root = Mock()
        self.ui.root.get_process_id.return_value = 123
        self.entry.get_interfaces.return_value = ["Text", "Action"]
        text = "蓝绿 A/B 🎨"

        def receive(pid, payload, locate):
            self.assertEqual((pid, payload), (123, text))
            locate()
            self.entry.get_text.return_value = payload

        with patch("x11_text.drop_text", side_effect=receive) as drop:
            self.assertEqual(self.submit([([], text)]), "sent")
        drop.assert_called_once()
        self.ui.drop_location.assert_called_once_with(self.n, self.q, self.entry)
        self.entry.set_text_contents.assert_not_called()
        self.ui.press.assert_called_once_with(self.other)
        self.verified.assert_called_once_with(self.n, text)

    def test_drop_without_matching_readback_does_not_submit(self):
        self.ui.root = Mock()
        self.entry.get_interfaces.return_value = ["Text"]
        with patch("x11_text.drop_text") as drop:
            self.assertEqual(self.submit([([], "绿色")]), "draft")
        drop.assert_called_once()
        self.ui.press.assert_not_called()

    def test_identical_other_is_not_appended_to_a_second_time(self):
        self.entry.get_text.return_value = "绿色"
        self.assertEqual(self.submit([([], "绿色")]), "sent")
        self.entry.set_text_contents.assert_not_called()
        self.ui.press.assert_called_once_with(self.other)

    def test_native_text_changed_during_last_check(self):
        self.ui.read.side_effect = ["", "绿色", "用户修改后的草稿"]
        self.assertEqual(self.submit([([], "绿色")]), "draft")
        self.ui.press.assert_not_called()
        self.verified.assert_not_called()

    def test_different_drop_target_is_rejected(self):
        self.ui.lookup.return_value = (self.options, node("entry"), self.buttons)
        with self.assertRaisesRegex(ValueError, "different form"):
            form.Desktop.drop_location(self.ui, self.n, self.q, self.entry)
        self.entry.set_text_contents.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("Xlib"), "requires python3-xlib")
    def test_existing_drag_does_not_touch_selection(self):
        from x11_text import drop_text

        fake = Mock()
        fake.get_selection_owner.return_value = object()
        with patch("x11_text.window_for"), patch("Xlib.display.Display", return_value=fake):
            with self.assertRaisesRegex(ValueError, "another drag"):
                drop_text(123, "绿色", lambda: ((1, 2, 300, 400), (50, 60)))
        fake.screen.assert_not_called()
        fake.close.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec("Xlib"), "requires python3-xlib")
    def test_moved_form_aborts_before_drop(self):
        from x11_text import drop_text

        first = ((1, 2, 300, 400), (50, 60))
        moved = ((1, 2, 300, 400), (50, 100))
        locate = Mock(side_effect=[first, moved])
        with (
            patch("Xlib.display.Display"),
            patch("x11_text.window_for"),
            patch("x11_text.transfer") as send,
        ):
            drop_text(123, "绿色", locate)
            self.assertFalse(send.call_args.args[-1]())

    def test_read_uses_atspi_text_interface(self):
        class Entry:
            def get_text(self):
                raise AssertionError("Accessible.get_text takes no offsets")

        entry = Entry()
        api = Mock()
        api.Text.get_text.return_value = "已有文字"
        self.assertEqual(form.Desktop.read(Mock(a=api), entry), "已有文字")
        api.Text.get_text.assert_called_once_with(entry, 0, -1)

    def test_wait_for_delayed_text_and_submit(self):
        self.ui.read.side_effect = ["", "", "绿色", "绿色", "绿色", "绿色"]
        initial = self.options, self.entry, self.options
        ready = self.options, self.entry, self.buttons
        self.ui.get.side_effect = [initial, initial, initial, ready, ready, ready]
        self.ui.enabled.side_effect = [False, True]
        self.assertEqual(self.submit([([], "绿色")]), "sent")
        self.entry.set_text_contents.assert_called_once_with("绿色")
        self.ui.press.assert_called_once_with(self.other)

    def test_stop_if_typed_text_changed(self):
        self.ui.read.side_effect = ["", "用户的草稿"]
        self.assertEqual(self.submit([([], "绿色")]), "draft")
        self.entry.set_text_contents.assert_called_once_with("绿色")
        self.ui.press.assert_not_called()

    def test_no_second_press_on_missing_checked_state(self):
        self.n = replace(self.n, questions=(replace(self.q, multi=True),))
        self.assertEqual(self.submit([([0, 1], "")]), "draft")
        self.ui.press.assert_called_once_with(self.options[0])
        self.verified.assert_not_called()

    def test_delayed_checked_state(self):
        self.n = replace(self.n, questions=(replace(self.q, multi=True),))
        self.ui.checked.side_effect = [
            False,
            False,
            False,
            False,
            True,
            False,
            True,
            False,
            True,
            True,
        ]
        self.assertEqual(self.submit([([0, 1], "")]), "sent")
        self.assertEqual(
            self.ui.press.call_args_list, [call(b) for b in [*self.options, self.send]]
        )

    def test_multi_choice_and_other(self):
        self.n = replace(self.n, questions=(replace(self.q, multi=True),))
        checked = set()
        self.ui.checked.side_effect = checked.__contains__
        self.ui.press.side_effect = checked.add
        self.assertEqual(self.submit([([0, 1], "绿色")]), "sent")
        self.assertEqual(
            self.ui.press.call_args_list, [call(b) for b in [*self.options, self.send]]
        )
        self.verified.assert_called_once_with(self.n, "红色, 蓝色, 绿色")

    def test_multiple_questions_and_invalid_answers(self):
        n = replace(self.n, questions=(self.q, Question("尺寸？", ("小", "大"))))
        self.assertEqual(
            form.words_for(n, [([0], ""), ([], "中")]), "选什么颜色？ → 红色\n尺寸？ → 中"
        )
        for answer in [
            ([], ""),
            ([2], ""),
            ([True], ""),
            ([1, 1], ""),
            ([0, 1], ""),
            ([0], "绿色"),
            ([], "两\n行"),
        ]:
            with self.assertRaises(ValueError):
                form.words_for(self.n, [answer])
        ambiguous = replace(self.n, questions=(replace(self.q, options=("红色", "红色")),))
        with self.assertRaises(ValueError):
            form.words_for(ambiguous, [([0], "")])

    def test_stale_before_open_or_before_press(self):
        self.fresh.return_value = False
        self.assertEqual(self.submit([([1], "")]), "changed")
        self.ui.get.assert_not_called()
        self.fresh.side_effect = [True, True, False]
        self.assertEqual(self.submit([([1], "")]), "changed")
        self.ui.press.assert_not_called()
        self.verified.assert_not_called()

    def test_unconfirmed_reply_is_never_sent_twice(self):
        self.verified.return_value = False
        self.assertEqual(self.submit([([0], "")]), "unknown")
        self.ui.press.assert_called_once_with(self.options[0])
        self.assertGreater(self.verified.call_count, 1)

    def test_press_failure_is_not_retried(self):
        self.ui.press.side_effect = ValueError("refused")
        with self.assertRaises(ValueError):
            self.submit([([1], "")])
        self.ui.press.assert_called_once_with(self.options[1])
        self.verified.assert_not_called()

    def test_keep_existing_drafts(self):
        self.ui.checked.return_value = True
        self.assertEqual(self.submit([([1], "")]), "draft")
        self.ui.checked.return_value = False
        self.entry.get_text.return_value = "已有文字"
        with self.assertRaisesRegex(ValueError, "existing draft"):
            self.submit([([], "绿色")])
        self.entry.set_text_contents.assert_not_called()
        self.ui.press.assert_not_called()

    def test_find_form_uses_correct_heading_prompt_and_controls(self):
        root = self.root()
        options, entry, controls = form.find_form(root, self.n, self.q)
        self.assertEqual(options, self.options)
        self.assertIs(entry, self.entry)
        self.assertEqual(controls, self.buttons)
        self.assertIsNone(form.find_form(root, replace(self.n, title="礼盒"), self.q))
        self.assertIsNone(form.find_form(root, self.n, replace(self.q, prompt="换个颜色？")))

    def test_recommended_option_is_displayed_first_but_keeps_original_index(self):
        self.buttons[:2] = [button(1, "蓝色"), button(2, "红色")]
        options, _, _ = form.find_form(self.root(), self.n, replace(self.q, recommended=1))
        self.assertEqual(options, [self.buttons[1], self.buttons[0]])

    def test_reject_ambiguous_buttons(self):
        with self.assertRaises(ValueError):
            form.find_form(self.root(button(1, "红色")), self.n, self.q)
        self.buttons.append(node("push button", "发送答案"))
        with self.assertRaises(ValueError):
            self.submit([([], "绿色")])
        self.ui.press.assert_not_called()


if __name__ == "__main__":
    unittest.main()

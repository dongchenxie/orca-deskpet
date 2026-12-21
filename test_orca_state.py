"""Run with python3 -B -m unittest test_orca_state. All CLI calls are mocked."""

import json
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch

import orca_state as state


def tree(*agents, kind="git", environment="local", selector="identity:test"):
    return dict(
        workspaceKind=kind,
        displayName="工作区",
        worktreeId="test",
        address=dict(environment=environment, worktree=selector),
        agents=agents,
    )


def item(uid="a", number=12, **kwargs):
    row = dict(
        uid=uid,
        number=number,
        owner=dict(botId="demo_bot", name="示例助手"),
        title="核对日期",
        status="needs_you",
        updatedAt="2025-01-01T00:00:00Z",
        question=dict(
            eventId="ev",
            gist="内容",
            text="私密文字",
            decisions=[dict(question="哪天？", replies=["私密选项"])],
        ),
    )
    row.update(kwargs)
    return row


class LocalOnly(unittest.TestCase):
    def setUp(self):
        # Even if an assertion fails, never touch a real CLI or desktop session.
        exe = patch.object(state, "_orca", return_value="orca-ide")
        run = patch.object(state.subprocess, "run")
        exe.start()
        self.addCleanup(exe.stop)
        self.run = run.start()
        self.addCleanup(run.stop)

    def test_status_call(self):
        self.run.return_value.stdout = json.dumps(dict(ok=True, result=dict(worktrees=[])))
        self.assertEqual(state._agents(), state.Snapshot())
        argv = self.run.call_args.args[0]
        self.assertEqual(
            argv,
            ["orca-ide", "worktree", "ps", "--limit", "10000", "--environment", "local", "--json"],
        )
        self.assertIs(self.run.call_args.kwargs["stderr"], subprocess.DEVNULL)
        for output in ('{"ok": false}', "{}", '{"ok":true,"result":{}}', "bad"):
            self.run.return_value.stdout = output
            with self.assertRaises(ValueError):
                state._agents()

    @patch.object(state, "_read")
    def test_visible_agents(self, read):
        waiting = dict(
            state="waiting",
            paneKey="1",
            taskTitle="确认日期",
            address="term_01",
            stateStartedAt=1,
            prompt="私密提示",
            lastAssistantMessage="私密提问？",
        )
        blocked = dict(state="blocked", address="orca_session_id:abc", paneKey="2")
        read.return_value = dict(
            worktrees=[
                tree(
                    waiting,
                    waiting,
                    blocked,
                    dict(state="working"),
                    dict(state="done"),
                    dict(state="failed"),
                    dict(state="idle"),
                    dict(blocked, activity=dict(listed=False), paneKey="3"),
                    dict(waiting, interrupted=True, paneKey="4"),
                ),
                tree(blocked, environment="remote"),
                dict(tree(waiting), isArchived=True),
            ]
        )
        snap = state._agents()
        self.assertEqual((snap.working, snap.done, snap.failed), (1, 1, 1))
        self.assertEqual(len(snap.notices), 2)
        self.assertNotIn("私密", repr(snap))
        first, second = snap.notices
        self.assertEqual(first.route, ("terminal", "term_01"))
        self.assertEqual(second.route, ("worktree", "identity:test"))
        waiting.update(taskTitle="另一个标题", updatedAt=12345)
        self.assertEqual(first.key, state._agents().notices[0].key)
        waiting.update(stateStartedAt=2)
        self.assertNotEqual(first.key, state._agents().notices[0].key)
        read.return_value = dict(worktrees=[tree(blocked, kind="folder-workspace")])
        self.assertEqual(state._agents().notices[0].route, ())

    @patch.object(state, "_read")
    def test_local_roster_and_pagination(self, read):
        read.side_effect = [
            dict(
                bots=[
                    dict(id="a", name="A"),
                    dict(id="b", on="host"),
                    dict(id="c", onClient="client"),
                    dict(id="--help"),
                ]
            ),
            dict(items=[item(), item("b", 2, status="done")], cursor="next"),
            dict(
                items=[
                    item("c", 3, snoozedUntil="2099-12-20T10:00:00Z"),
                    item("d", 4, snoozedUntil=1000),
                ]
            ),
        ]
        self.assertEqual(state._roster(), {"a": "A"})
        notices = list(state._items("a", "A").values())
        self.assertEqual(len(notices), 2)
        self.assertEqual(notices[0].source, "示例助手 · #12")
        self.assertEqual(notices[0].route, ("bot", "demo_bot", "12"))
        self.assertEqual(notices[0].updated, 1735689600000)
        self.assertEqual(notices[0].question, "哪天？")
        self.assertNotIn("私密", repr(notices))
        self.assertEqual(
            read.call_args.args,
            (
                "bot",
                "item",
                "list",
                "--bot",
                "a",
                "--status",
                "needs-you",
                "--limit",
                "100",
                "--cursor",
                "next",
            ),
        )

    @patch.object(state, "_read", return_value=dict(items=[], nextCursor="x"))
    def test_repeating_cursor(self, read):
        with self.assertRaises(ValueError):
            state._items("a", "A")
        self.assertEqual(read.call_count, 2)

    def test_new_event_only(self):
        def notice(**fields):
            return state._item(item(**fields), "a", "A")[1]

        self.assertEqual(notice().key, notice(updatedAt=1, version=20).key)
        gist = notice(question=dict(eventId="ev2", gist="请核对", text="私密"))
        self.assertEqual(gist.question, "请核对")
        self.assertNotEqual(gist.key, notice().key)
        a, b = (notice(question=dict(text=q)) for q in ("第一问", "第二问"))
        self.assertNotEqual(a.key, b.key)
        self.assertEqual(b.question, "第二问")

    def test_structured_decisions_preserve_order_and_exact_text(self):
        prompt = "  选择哪一项？\n" + "长" * 650
        label = "  下周一\n（上午）  "
        question = dict(
            eventId="evt_1",
            decisions=[
                dict(
                    question=prompt,
                    multi=True,
                    replies=[
                        dict(label="今天", recommended=False),
                        dict(label=label, recommended=True, detail="可同时选两项。"),
                    ],
                ),
                dict(question="有备注吗？", replies=[]),
                dict(question="时区？", replies=[dict(label="UTC"), dict(label="本地")]),
            ],
        )
        row = item("uid_1", version=17, question=question)
        notice = state._item(row, "a", "A")[1]
        self.assertEqual((notice.uid, notice.version, notice.event_id), ("uid_1", 17, "evt_1"))
        self.assertEqual(
            notice.questions,
            (
                state.Question(prompt, ("今天", label), 1, True, ("", "可同时选两项。")),
                state.Question("有备注吗？"),
                state.Question("时区？", ("UTC", "本地"), details=("", "")),
            ),
        )
        updated = state._item(dict(row, version=18), "a", "A")[1]
        self.assertEqual(updated.key, notice.key)
        self.assertNotEqual(updated.version, notice.version)
        self.run.assert_not_called()

    def test_malformed_decision_keeps_navigation_only(self):
        good = dict(question="选择？", replies=[dict(label="好", recommended=True)])
        for bad in [
            None,
            {},
            dict(question=1),
            dict(question=" \t"),
            dict(good, replies="invalid"),
            dict(good, replies=[None]),
            dict(good, multi=1),
            dict(good, replies=[dict(label="好", detail=None)]),
            dict(good, replies=[dict(label="好"), dict(label=3)]),
            dict(good, replies=[dict(label="选项\0截断")]),
            dict(good, replies=[dict(label="好", recommended="false")]),
        ]:
            row = item(version=3, question=dict(eventId="evt", decisions=[good, bad]))
            notice = state._item(row, "a", "A")[1]
            self.assertEqual(notice.questions, ())
            self.assertEqual(notice.route, ("bot", "demo_bot", "12"))
        self.run.assert_not_called()

    def test_answer_requires_stable_identity(self):
        q = dict(eventId="evt", decisions=[dict(question="你的建议？", replies=[])])
        row = item(version=1, question=q)
        for fields in [
            dict(uid=None),
            dict(uid=12),
            dict(version="1"),
            dict(version=True),
            dict(version=0),
            dict(question=dict(q, eventId="")),
            dict(question=dict(eventId="evt", text="仅提示")),
        ]:
            notice = state._item(dict(row, **fields), "a", "A")[1]
            self.assertFalse(notice.questions)
            self.assertEqual(notice.route, ("bot", "demo_bot", "12"))

    def test_navigation(self):
        self.run.return_value.returncode = 0
        for route, argv in [
            (("bot", "demo_bot", "12"), ["gio", "open", "orca://bot/demo_bot?botItem=12"]),
            (
                ("terminal", "term_abc"),
                [
                    "orca-ide",
                    "terminal",
                    "switch",
                    "--terminal",
                    "term_abc",
                    "--environment",
                    "local",
                ],
            ),
            (
                ("worktree", "id:demo::example tree"),
                [
                    "orca-ide",
                    "worktree",
                    "activate",
                    "--worktree",
                    "id:demo::example tree",
                    "--environment",
                    "local",
                ],
            ),
        ]:
            self.assertTrue(state.navigate(state.Notice("k", "", "", "", route)))
            self.assertEqual(self.run.call_args.args[0], argv)
            self.assertFalse(self.run.call_args.kwargs.get("shell"))

    def test_safe_fallback(self):
        self.run.side_effect = OSError()
        for route in [
            ("bot", "access-request", "1"),
            ("bot", "a", "1&x=2"),
            ("bot", "a", "0"),
            ("bot", "a/b", "1"),
            ("worktree", "--help"),
            ("terminal", "term_x;echo"),
            ("approve", "x"),
            (),
        ]:
            self.run.reset_mock()
            self.assertFalse(state.navigate(state.Notice("k", "", "", "", route)))
            self.assertEqual(self.run.call_count, 1)
            self.assertEqual(self.run.call_args.args[0], ["wmctrl", "-xa", "orca-ide.orca-ide"])
        self.run.side_effect = [subprocess.TimeoutExpired("gio", 5), Mock(returncode=0)]
        self.assertTrue(state.navigate(state.Notice("k", "", "", "", ("bot", "a", "1"))))

    @patch.object(state, "_read")
    def test_monitor_dedup_and_refresh(self, read):
        read.side_effect = [
            dict(worktrees=[]),
            dict(bots=[dict(id="a"), dict(id="b")]),
            dict(items=[item()]),
            dict(items=[item(title="新标题", updatedAt=1800000000)]),
            dict(worktrees=[]),
            dict(bots=[dict(id="a")]),
            dict(items=[]),
        ]
        mon = state.Monitor()
        for _ in range(3):
            self.assertTrue(mon._step(0).partial)
        self.assertIsNone(mon._step(0.3))
        snap = mon._step(1)
        self.assertFalse(snap.partial)
        self.assertEqual(snap.bot_count, 2)
        self.assertEqual([n.title for n in snap.notices], ["新标题"])
        mon.refresh()
        for _ in range(3):
            snap = mon._step(2)
        self.assertEqual(snap, state.Snapshot(bot_count=1))
        self.run.assert_not_called()

    @patch.object(state, "_read")
    def test_poll_intervals_and_stagger(self, read):
        def reply(*args):
            if args[:2] == ("worktree", "ps"):
                return dict(worktrees=[])
            if args[:2] == ("bot", "list"):
                return dict(bots=[dict(id=str(i)) for i in range(8)])
            return dict(items=[])

        read.side_effect = reply
        mon = state.Monitor()
        for tick in range(1000):
            mon._step(tick / 10)
        commands = [call.args[:2] for call in read.call_args_list]
        self.assertEqual(commands.count(("worktree", "ps")), 17)
        self.assertEqual(commands.count(("bot", "list")), 2)
        self.assertEqual(commands.count(("bot", "item")), 32)

    @patch.object(state, "_read")
    def test_offline_at_start(self, read):
        read.side_effect = [OSError(), dict(worktrees=[]), dict(bots=[])]
        mon = state.Monitor()
        self.assertFalse(mon._step(0).online)
        self.assertIsNone(mon._step(1))
        self.assertTrue(mon._step(6).online)
        self.assertEqual(mon._step(6), state.Snapshot())

    @patch.object(state, "_read")
    def test_transient_offline_and_recovery(self, read):
        work = dict(worktrees=[tree(dict(state="waiting"))])
        read.side_effect = [work, OSError(), ValueError(), work]
        mon = state.Monitor()
        original = mon._step(0)
        failed_once = mon._step(6)
        self.assertTrue(failed_once.partial)
        self.assertTrue(failed_once.online)
        self.assertEqual(failed_once.notices, original.notices)
        self.assertFalse(mon._step(12).online)
        self.assertIsNone(mon._step(13))
        self.assertEqual(mon._step(24), original)

    @patch.object(state, "_read")
    def test_failed_page_does_not_clear_notices(self, read):
        read.side_effect = [
            dict(worktrees=[]),
            dict(bots=[dict(id="a")]),
            dict(items=[item()]),
            dict(worktrees=[]),
            dict(items=[], nextCursor="more"),
            OSError(),
            dict(worktrees=[]),
        ]
        mon = state.Monitor()
        for _ in range(3):
            old = mon._step(0)
        mon._step(25)
        stale = mon._step(25)
        self.assertTrue(stale.partial)
        self.assertEqual(stale.notices, old.notices)
        self.assertFalse(mon._step(91).notices)

    @patch.object(state, "_read", return_value=dict(worktrees=[]))
    def test_stop(self, read):
        stop = threading.Event()
        state.Monitor().loop(lambda _: stop.set(), stop)
        self.assertTrue(stop.is_set())
        read.assert_called_once()


if __name__ == "__main__":
    unittest.main()

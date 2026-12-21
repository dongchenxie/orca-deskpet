"""Synthetic Orca preflight and receipt fixtures. No live Orca process is used."""

import subprocess
import unittest
from dataclasses import replace
from unittest.mock import patch

import orca_state as state
from receipt import fresh, verified


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        reader = patch.object(state, "_read")
        self.read = reader.start()
        self.addCleanup(reader.stop)
        runner = patch.object(state.subprocess, "run", side_effect=AssertionError("No commands"))
        runner.start()
        self.addCleanup(runner.stop)
        self.decision = dict(
            question="哪天？",
            multi=True,
            replies=[
                dict(label="周一", recommended=True, detail="上午"),
                dict(label="周三", recommended=False),
            ],
        )
        self.ask = dict(eventId="e41", decisions=[self.decision])
        self.row = dict(
            uid="demo_item",
            owner=dict(botId="demo_bot"),
            number=4,
            status="needs_you",
            question=self.ask,
            version=6,
        )
        self.n = state._item(self.row, "demo_bot", "示例助手")[1]
        self.words = "周一, 周三, 补充\n保留空格  "
        self.reply = dict(
            id="e42",
            kind="commented",
            actor=dict(kind="owner"),
            data=dict(answers="e41", text=self.words),
            at=1900000000000,
        )
        self.read.return_value = dict(item=self.row, events=[])

    def test_preflight_and_receipt_use_independent_reads(self):
        self.assertTrue(fresh(self.n))
        self.read.assert_called_once_with("bot", "item", "show", "demo_item")
        self.read.reset_mock()
        self.read.return_value = dict(
            item=dict(self.row, version=7, status="working", question=None),
            events=[dict(kind="status"), self.reply],
        )
        self.assertTrue(verified(self.n, self.words))
        self.read.assert_called_once_with("bot", "item", "show", "demo_item", "--after", "e41")

    def test_reject_wrong_target(self):
        for fields in [
            dict(uid="other"),
            dict(owner=None),
            dict(owner=dict(botId="other")),
            dict(number=5),
            dict(number="4"),
        ]:
            self.read.return_value = dict(item=dict(self.row, **fields), events=[self.reply])
            self.assertFalse(fresh(self.n))
            self.assertFalse(verified(self.n, self.words))

    def test_reject_changed_question(self):
        for fields in [
            dict(status="working"),
            dict(version=7),
            dict(question=None),
            dict(question=dict(self.ask, eventId="e43")),
            dict(snoozedUntil="2099-01-01T00:00:00Z"),
        ]:
            self.read.return_value = dict(item=dict(self.row, **fields))
            self.assertFalse(fresh(self.n))
        for changes in [
            dict(multi=False),
            dict(question="哪月？"),
            dict(replies=list(reversed(self.decision["replies"]))),
            dict(
                replies=[
                    dict(label="周一", recommended=True, detail="下午"),
                    self.decision["replies"][1],
                ]
            ),
        ]:
            ask = dict(self.ask, decisions=[dict(self.decision, **changes)])
            self.read.return_value = dict(item=dict(self.row, question=ask))
            self.assertFalse(fresh(self.n))
        self.read.return_value = dict(item=self.row)
        self.assertFalse(fresh(replace(self.n, key="stale")))

    def test_reject_non_answers_and_inexact_text(self):
        for fields in [
            dict(kind="status"),
            dict(actor="owner"),
            dict(actor=dict(kind="bot")),
            dict(actor=dict(kind="owner", person=dict(accountId="teammate"))),
            dict(data=None),
            dict(data=dict(text=self.words)),
            dict(data=dict(answers="e40", text=self.words)),
            dict(data=dict(answers="e41", text=self.words.strip())),
        ]:
            self.read.return_value = dict(item=self.row, events=[dict(self.reply, **fields)])
            self.assertFalse(verified(self.n, self.words))

    def test_no_read_for_invalid_input(self):
        for fields in [
            dict(uid="--help"),
            dict(event_id="--help"),
            dict(route=()),
            dict(questions=()),
            dict(version=0),
            dict(version=True),
        ]:
            n = replace(self.n, **fields)
            self.assertFalse(fresh(n))
            self.assertFalse(verified(n, self.words))
        self.assertFalse(verified(self.n, "   "))
        self.read.assert_not_called()

    def test_fail_closed(self):
        for response in [None, {}, dict(item=[]), dict(item=dict(self.row, owner="demo_bot"))]:
            self.read.return_value = response
            self.assertFalse(fresh(self.n))
            self.assertFalse(verified(self.n, self.words))
        self.read.return_value = dict(item=self.row, events="invalid")
        self.assertFalse(verified(self.n, self.words))
        for error in [OSError(), ValueError(), subprocess.TimeoutExpired("show", 5)]:
            self.read.side_effect = error
            self.assertFalse(fresh(self.n))
            self.assertFalse(verified(self.n, self.words))


if __name__ == "__main__":
    unittest.main()

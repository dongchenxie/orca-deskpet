"""No live CLI commands. All tests use invented bot and session identifiers."""

import unittest
from unittest.mock import patch

import messenger as m

SID = "10000000-0000-4000-8000-000000000001"
OTHER = "10000000-0000-4000-8000-000000000002"


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.agent = dict(
            kind="chat",
            workspace="Orchid",
            orcaSessionId=SID,
            lastAssistantMessage="Ready",
            updatedAt=1700000000,
        )
        self.item = dict(id=SID, home=True, closed=False, title="Home")
        self.bots = [
            dict(id="botA", name="Orchid"),
            dict(id="elsewhere", name="Cloud", on="remote"),
        ]
        self.agents = [self.agent, dict(self.agent, orcaSessionId=OTHER)]
        self.directory = [self.item]
        self.result = dict(status="accepted", receipt=dict(orcaSessionId=SID, requestId="id"))
        self.actions = []
        self.events = []
        for mock in (
            patch.object(m, "_index", {}),
            patch.object(m, "_expires", 0),
            patch.object(m.state, "_read", side_effect=self.command),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.chat = m.read_chats()[0]

    def command(self, *args):
        if args == ("agent", "list"):
            return {"agents": self.agents}
        if args == ("bot", "list"):
            return {"bots": self.bots}
        if args == ("bot", "chats", "--bot", "botA"):
            return {"chats": self.directory}
        if args[:2] == ("agent", "read"):
            return {"orcaSessionId": SID, "kind": "chat", "entries": self.events}
        self.actions.append(args)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def test_directory_cached_but_preview_live(self):
        self.assertEqual(
            self.chat, m.Chat(SID, "botA", "Orchid", "Home", "Ready", 1700000000000, True)
        )
        self.agent.update(lastAssistantMessage="All done")
        m.state._read.reset_mock()
        chats = m.read_chats()
        self.assertEqual(len(chats), 1)
        self.assertEqual(chats[0].preview, "All done")
        m.state._read.assert_called_once_with("agent", "list")
        self.assertEqual(self.actions, [])

    def test_dispatch_uses_exact_session_and_text(self):
        text = 'Quoted "message" test --now'
        self.assertEqual(m.send_message(self.chat, text), "accepted")
        self.assertEqual(
            self.actions, [("agent", "send", "--id", "orca_session_id:" + SID, "--text", text)]
        )

    def test_malformed_text_does_nothing(self):
        for text in ("   ", None, 1, "--now", " --environment", "x\x00y", "a" * 4001):
            self.assertEqual(m.send_message(self.chat, text), "invalid")
        self.assertEqual(self.actions, [])

    def test_stale_directory_never_overrides_fresh_identity(self):
        for source, delta in [
            (self.agent, dict(kind="terminal")),
            (self.agent, dict(workspace="Changed")),
            (self.item, dict(closed=True)),
            (self.item, dict(title="Changed")),
            (self.item, dict(homeOf="other")),
            (self.item, dict(id=OTHER)),
            (self.bots[0], dict(onClient="remote")),
        ]:
            with patch.dict(source, delta):
                self.assertEqual(m.send_message(self.chat, "hello"), "changed")
                self.assertFalse(m.open_chat(self.chat))
                self.assertEqual(m.read_reply(self.chat), "")
        self.assertEqual(self.actions, [])

    def test_ambiguous_agent_not_actionable(self):
        self.agents.append(self.agent.copy())
        self.assertEqual(m.read_chats(), ())
        self.assertEqual(m.send_message(self.chat, "hello"), "changed")
        self.assertEqual(self.actions, [])

    def test_ambiguous_directory_not_actionable(self):
        self.directory.append(dict(self.item, title="An unrelated conversation"))
        self.assertEqual(m.send_message(self.chat, "hello"), "changed")
        self.assertEqual(self.actions, [])

    def test_no_automatic_retry_and_require_exact_receipt(self):
        for result in (
            TimeoutError(),
            {},
            {"status": "refused"},
            dict(status="accepted", receipt=dict(orcaSessionId=OTHER, requestId="id")),
        ):
            self.result = result
            self.actions.clear()
            self.assertEqual(m.send_message(self.chat, "hello"), "unknown")
            self.assertEqual(len(self.actions), 1)

    def test_open_exact_chat(self):
        self.assertTrue(m.open_chat(self.chat))
        self.assertEqual(self.actions, [("bot", "chats", "open", SID, "--bot", "botA", "--focus")])

    def test_read_only_assistant_messages(self):
        self.events = [
            dict(kind="message", role="assistant", text="Earlier"),
            dict(kind="message", role="assistant", text="Last\nreply"),
            dict(kind="tool", text="Tool data"),
            dict(kind="message", role="user", text="User input"),
        ]
        self.assertEqual(m.read_reply(self.chat), "Last\nreply")
        self.assertEqual(self.actions, [])


if __name__ == "__main__":
    unittest.main()

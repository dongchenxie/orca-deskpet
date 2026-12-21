"""Desktop inbox for active, local Orca Bot chats. All CLI calls block."""

import re
import threading
import time
from dataclasses import dataclass

import orca_state as state


@dataclass(frozen=True)
class Chat:
    sid: str
    bot: str
    name: str
    title: str
    preview: str
    updated: int
    home: bool = False


_SID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
_lock = threading.Lock()
_index = {}
_expires = 0.0


def _directory(bot, name):
    """Only use a bot's unambiguous, open, local conversations."""
    result = state._read("bot", "chats", "--bot", bot)
    rows = state._rows(result, "chats")
    chats = {}
    seen = set()
    for row in rows:
        sid = row.get("id")
        if not isinstance(sid, str) or not _SID.fullmatch(sid):
            continue
        if sid in seen:
            chats.pop(sid, None)
            continue
        seen.add(sid)
        if row.get("closed") is not False:
            continue
        home = row.get("home") is True
        if home and row.get("homeOf", "owner") != "owner":
            continue
        title = state._text(row.get("title")) or ("主聊天" if home else "聊天 " + sid[:8])
        chats[sid] = Chat(sid, bot, name, title, "", state._millis(row.get("lastActivityAt")), home)
    return chats


def _agents():
    agents = {}
    for row in state._rows(state._read("agent", "list"), "agents"):
        sid = row.get("orcaSessionId")
        if row.get("kind") == "chat" and isinstance(sid, str) and _SID.fullmatch(sid):
            agents[sid] = row if sid not in agents else None
    return agents


def read_chats() -> tuple[Chat, ...]:
    """Read one live status list per poll. Cache only title and ownership discovery."""
    global _index, _expires
    agents = _agents()
    with _lock:
        if time.monotonic() >= _expires:
            index = {}
            for bot, name in state._roster().items():
                if not any(a and state._text(a.get("workspace")) == name for a in agents.values()):
                    continue
                for sid, item in _directory(bot, name).items():
                    index[sid] = item if sid not in index else None
            _index = index
            _expires = time.monotonic() + 60
        directory = _index
    result = []
    for sid, a in agents.items():
        item = directory.get(sid)
        if not a or not item or state._text(a.get("workspace")) != item.name:
            continue
        preview = state._text(a.get("lastAssistantMessage"), 240)
        result.append(
            Chat(
                sid,
                item.bot,
                item.name,
                item.title,
                preview,
                state._millis(a.get("updatedAt")) or item.updated,
                item.home,
            )
        )
    return tuple(sorted(result, key=lambda c: (-c.updated, c.name, c.sid)))


def _current(chat):
    # Never send on the strength of the discovery cache. Session IDs are stable
    # across turns, so a new incoming message alone need not invalidate a draft.
    if (
        not isinstance(chat, Chat)
        or not isinstance(chat.sid, str)
        or not _SID.fullmatch(chat.sid)
        or not state._bot_id(chat.bot)
        or chat.bot.startswith("-")
        or state._roster().get(chat.bot) != chat.name
    ):
        return False
    agent = _agents().get(chat.sid)
    if not agent or state._text(agent.get("workspace")) != chat.name:
        return False
    exact = _directory(chat.bot, chat.name).get(chat.sid)
    return bool(exact and exact.title == chat.title and exact.home == chat.home)


def send_message(chat, text):
    """Called on a user's explicit Send. Never retry, interrupt a turn or target a terminal."""
    text = state._literal(text).strip()
    if not text or len(text) > 4000 or text.startswith("-"):
        return "invalid"
    try:
        if not _current(chat):
            return "changed"
    except state._ERRORS:
        return "changed"
    try:
        result = state._read("agent", "send", "--id", "orca_session_id:" + chat.sid, "--text", text)
        receipt = result.get("receipt")
        if (
            result.get("status") == "accepted"
            and isinstance(receipt, dict)
            and receipt.get("orcaSessionId") == chat.sid
            and receipt.get("requestId")
        ):
            return "accepted"
    except state._ERRORS:
        pass
    return "unknown"


def open_chat(chat):
    """Only called on explicit navigation."""
    try:
        if not _current(chat):
            return False
        state._read("bot", "chats", "open", chat.sid, "--bot", chat.bot, "--focus")
        return True
    except state._ERRORS:
        return False


def read_reply(chat):
    """Return only the newest assistant message, excluding tool output and user text."""
    try:
        if not _current(chat):
            return ""
        data = state._read("agent", "read", "orca_session_id:" + chat.sid, "--limit", "20")
        if data.get("kind") != "chat" or data.get("orcaSessionId") != chat.sid:
            return ""
        for event in reversed(state._rows(data, "entries")):
            if event.get("kind") == "message" and event.get("role") == "assistant":
                text = state._literal(event.get("text"))
                return text if len(text) <= 32000 else text[:32000] + "…"
    except state._ERRORS:
        pass
    return ""

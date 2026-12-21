"""Read local Orca status in memory. Only navigate() can trigger a UI action."""

import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class Question:
    prompt: str
    options: tuple[str, ...] = ()
    recommended: int = -1  # zero-based, -1 if there is no single recommendation
    multi: bool = False
    details: tuple[str, ...] = ()  # aligned with options, "" for missing details


@dataclass(frozen=True)
class Notice:
    key: str
    source: str
    title: str
    question: str
    route: tuple[str, ...]
    updated: int = 0  # UTC epoch milliseconds
    questions: tuple[Question, ...] = ()
    version: int = 0
    uid: str = ""
    event_id: str = ""


@dataclass(frozen=True)
class Snapshot:
    notices: tuple[Notice, ...] = ()
    working: int = 0
    done: int = 0
    failed: int = 0
    online: bool = True
    partial: bool = False
    bot_count: int = 0


def _orca():
    return shutil.which("orca-ide") or str(Path.home() / "bin" / "orca-ide")


def _read(*args):
    proc = subprocess.run(
        [_orca(), *args, "--environment", "local", "--json"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=True,
    )
    data = json.loads(proc.stdout)
    if (
        not isinstance(data, dict)
        or data.get("ok") is not True
        or not isinstance(data.get("result"), dict)
    ):
        raise ValueError("Invalid Orca response")
    return data["result"]


def _rows(result, field):
    rows = result.get(field)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid Orca list")
    return rows


def _bot_id(value):
    return (
        isinstance(value, str)
        and value != "access-request"
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
    )


def _number(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,9}", value)


def _terminal(value):
    return isinstance(value, str) and re.fullmatch(r"term_[A-Za-z0-9_-]{1,128}", value)


def _worktree(value):
    return (
        isinstance(value, str)
        and value.isprintable()
        and re.fullmatch(r"(?:identity:|id:[A-Za-z0-9_-]{1,128}::).{1,2048}", value)
    )


def navigate(notice: Notice) -> bool:
    """Call only on a user click. No text from the conversation enters a command."""
    commands = []
    match notice.route:
        case ("bot", bot, item) if _bot_id(bot) and _number(item):
            commands.append(["gio", "open", f"orca://bot/{bot}?botItem={item}"])
        case ("terminal", term) if _terminal(term):
            commands.append(
                [_orca(), "terminal", "switch", "--terminal", term, "--environment", "local"]
            )
        case ("worktree", tree) if _worktree(tree):
            commands.append(
                [_orca(), "worktree", "activate", "--worktree", tree, "--environment", "local"]
            )
    commands.append(["wmctrl", "-xa", "orca-ide.orca-ide"])
    for command in commands:
        try:
            proc = subprocess.run(
                command,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    return False


def _text(value, limit=160):
    if not isinstance(value, str):
        return ""
    clean = " ".join(value.split())
    clean = "".join(char for char in clean if char.isprintable())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _millis(value):
    try:
        if isinstance(value, str) and not value.isdigit():
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            return int(date.timestamp() * 1000)
        number = float(value)
        return int(number if number >= 100_000_000_000 else number * 1000)
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def _key(*parts):
    # Stable across process restarts and unrelated title, version or read-status changes.
    return hashlib.blake2s(json.dumps(parts).encode(), digest_size=16).hexdigest()


def _agents():
    result = _read("worktree", "ps", "--limit", "10000")
    counts = dict(working=0, done=0, failed=0)
    pending = {}
    for tree in _rows(result, "worktrees"):
        addr = tree.get("address") or {}
        if tree.get("isArchived") or addr.get("environment") != "local":
            continue
        source = _text(tree.get("displayName")) or _text(tree.get("repo")) or "Orca"
        selector = addr.get("worktree")
        for i, agent in enumerate(tree.get("agents") or []):
            if (agent.get("activity") or {}).get("listed") is False or agent.get("interrupted"):
                continue
            state = agent.get("state")
            if state in counts:
                counts[state] += 1
            if state not in ("blocked", "waiting"):
                continue
            route = ()
            term = agent.get("address")
            if _terminal(term):
                route = ("terminal", term)
            elif tree.get("workspaceKind") == "git" and _worktree(selector):
                route = ("worktree", selector)
            pane = agent.get("paneKey") or term or i
            identity = _key("agent", tree.get("worktreeId") or selector or source, pane)
            key = _key(identity, state, agent.get("stateStartedAt"))
            title = (
                _text(agent.get("taskTitle"))
                or _text(agent.get("displayName"))
                or _text(agent.get("agentType"))
                or "Orca"
            )
            question = "等待你确认操作" if state == "blocked" else "等待你的回复"
            pending[identity] = Notice(
                key, source, title, question, route, _millis(agent.get("updatedAt"))
            )
    return Snapshot(tuple(pending.values()), **counts)


def _roster():
    return {
        bot["id"]: _text(bot.get("name")) or "Orca"
        for bot in _rows(_read("bot", "list"), "bots")
        if not bot.get("on")
        and not bot.get("onClient")
        and _bot_id(bot.get("id"))
        and not bot["id"].startswith("-")
    }


def _literal(value):
    """Keep Orca's exact text. GTK cannot display embedded NULs or lone surrogates."""
    if not isinstance(value, str) or not value.strip() or re.search(r"[\0\ud800-\udfff]", value):
        return ""
    return value


def _questions(decisions):
    # Never omit one broken choice or prompt, which could shift the answer order.
    result = []
    for decision in decisions:
        if not isinstance(decision, dict):
            return ()
        prompt = _literal(decision.get("question"))
        replies = decision.get("replies", [])
        multi = decision.get("multi", False)
        if not prompt or not isinstance(replies, list) or not isinstance(multi, bool):
            return ()
        options, picks, details = [], [], []
        for i, reply in enumerate(replies):
            if not isinstance(reply, dict) or not isinstance(reply.get("recommended", False), bool):
                return ()
            label = _literal(reply.get("label"))
            detail = reply.get("detail", "")
            if not label or (detail != "" and not _literal(detail)):
                return ()
            options.append(label)
            details.append(detail)
            if reply.get("recommended"):
                picks.append(i)
        pick = picks[0] if len(picks) == 1 else -1
        result.append(Question(prompt, tuple(options), pick, multi, tuple(details)))
    return tuple(result)


def _item(item, bot, name):
    if item.get("status") != "needs_you" or _millis(item.get("snoozedUntil")) > time.time() * 1000:
        return None
    owner = item.get("owner") or {}
    bot = owner.get("botId") or bot
    number = str(item.get("number"))
    if not (_bot_id(bot) and _number(number)):
        return None
    source = f"{_text(owner.get('name')) or name} · #{number}"
    title = _text(item.get("title")) or "待处理事项"
    question = item.get("question")
    if not isinstance(question, dict):
        question = {}
    decisions = question.get("decisions")
    if not isinstance(decisions, list):
        decisions = []
    parts = [_text(d.get("question"), 600) for d in decisions if isinstance(d, dict)]
    text = (
        _text(" ".join(filter(None, parts)), 600)
        or _text(question.get("gist"), 600)
        or _text(question.get("text"), 600)
        or "等待你的回复"
    )
    uid = _literal(item.get("uid"))
    event_id = _literal(question.get("eventId"))
    version = item.get("version")
    if type(version) is not int or version <= 0:
        version = 0
    questions = _questions(decisions) if uid and event_id and version else ()
    identity = _key("item", uid or (bot, number))
    key = _key(identity, event_id or text)
    return identity, Notice(
        key,
        source,
        title,
        text,
        ("bot", bot, number),
        _millis(item.get("updatedAt")),
        questions,
        version,
        uid,
        event_id,
    )


def _items(bot, name):
    args = ("bot", "item", "list", "--bot", bot, "--status", "needs-you", "--limit", "100")
    seen, pending = set(), {}
    page = ()
    while True:
        result = _read(*args, *page)
        for row in _rows(result, "items"):
            entry = _item(row, bot, name)
            if entry:
                uid, notice = entry
                pending[uid] = notice
        cursor = result.get("nextCursor", result.get("cursor"))
        if not cursor:
            return pending
        if (
            not isinstance(cursor, str)
            or not cursor.isprintable()
            or cursor.startswith("-")
            or cursor in seen
            or len(seen) >= 20
        ):
            raise ValueError("Invalid cursor")
        seen.add(cursor)
        page = ("--cursor", cursor)


_ERRORS = (
    OSError,
    subprocess.SubprocessError,
    ValueError,
    TypeError,
    AttributeError,
    RecursionError,
)


class Monitor:
    """Single worker with no overlapping processes. refresh() only wakes the worker."""

    def __init__(self):
        self._wake = threading.Event()
        self._agents = Snapshot(online=False)
        self._agents_due = self._roster_due = self._bot_slot = 0
        self._offline = 0
        self._roster_failed = True
        self._bots = {}
        self._due = {}
        self._cache = {}
        self._errors = set()

    def refresh(self):
        self._wake.set()

    def _snapshot(self):
        items = {}
        for _, notices in self._cache.values():
            for uid, notice in notices.items():
                if uid not in items or items[uid].updated < notice.updated:
                    items[uid] = notice
        notices = [*self._agents.notices, *items.values()]
        notices.sort(key=lambda n: (-n.updated, n.key))
        partial = bool(
            self._offline
            or self._roster_failed
            or self._errors
            or len(self._cache) != len(self._bots)
        )
        return replace(
            self._agents,
            notices=tuple(notices),
            partial=partial,
            online=self._agents.online and self._offline < 2,
            bot_count=len(self._bots),
        )

    def _step(self, now):
        if self._wake.is_set():
            self._wake.clear()
            self._agents_due = self._roster_due = self._bot_slot = 0
            self._due = dict.fromkeys(self._bots, 0)
        if now >= self._agents_due:
            try:
                self._agents = _agents()
                self._offline = 0
            except _ERRORS:
                self._offline += 1
                if self._offline >= 4:
                    self._agents = Snapshot(online=False)
            self._agents_due = now + min(30, 6 * max(1, self._offline))
        elif self._offline:
            return
        elif now >= self._roster_due:
            try:
                self._bots = _roster()
                self._due = {bot: self._due.get(bot, now) for bot in self._bots}
                self._cache = {b: item for b, item in self._cache.items() if b in self._bots}
                self._errors.intersection_update(self._bots)
                self._roster_failed = False
            except _ERRORS:
                self._roster_failed = True
            self._roster_due = now + (20 if self._roster_failed else 90)
        elif self._due and now >= self._bot_slot and min(self._due.values()) <= now:
            bot = min(self._due, key=self._due.get)
            try:
                self._cache[bot] = now, _items(bot, self._bots[bot])
                self._errors.discard(bot)
            except _ERRORS:
                self._errors.add(bot)
            self._due[bot] = now + 25
            self._bot_slot = now + 0.6
        else:
            return
        # Keep the last complete page set through a temporary CLI failure.
        self._cache = {b: item for b, item in self._cache.items() if now - item[0] < 90}
        return self._snapshot()

    def loop(self, emit, stop: threading.Event):
        while not stop.is_set():
            state = self._step(time.monotonic())
            if state is None:
                self._wake.wait(0.3)
            elif not stop.is_set():
                emit(state)

"""Two read-only checks for an Orca owner reply. No writes or retries here."""

import re

import orca_state as state
from orca_state import Notice


def _show(n, *, after=False):
    """Read the immutable item UID, checking the owner and number on every read."""
    if (
        not n.questions
        or type(n.version) is not int
        or n.version <= 0
        or len(n.route) != 3
        or n.route[0] != "bot"
        or not state._bot_id(n.route[1])
        or not state._number(n.route[2])
        or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,127}", n.uid)
        or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,127}", n.event_id)
    ):
        return None
    suffix = ("--after", n.event_id) if after else ()
    result = state._read("bot", "item", "show", n.uid, *suffix)
    item = result.get("item")
    if (
        not isinstance(item, dict)
        or item.get("uid") != n.uid
        or type(item.get("number")) is not int
        or str(item["number"]) != n.route[2]
        or (item.get("owner") or {}).get("botId") != n.route[1]
    ):
        return None
    return result


def fresh(n: Notice) -> bool:
    """Require the very same open question and answer choices the user saw."""
    try:
        result = _show(n)
        if not result:
            return False
        parsed = state._item(result["item"], n.route[1], "")
        if not parsed:  # no longer needs_you, snoozed, or malformed
            return False
        current = parsed[1]
        return (
            current.key == n.key
            and current.version == n.version
            and current.uid == n.uid
            and current.route == n.route
            and current.event_id == n.event_id
            and current.questions == n.questions
        )
    except state._ERRORS:
        return False


def verified(n: Notice, words: str) -> bool:
    """Require an exact owner answer to this question, even if the item already moved on."""
    if not state._literal(words):
        return False
    try:
        result = _show(n, after=True)
        if not result:
            return False
        for event in state._rows(result, "events"):
            actor, data = event.get("actor"), event.get("data")
            # Orca also gives shared teammates the owner role, with a separate person field.
            if (
                event.get("kind") == "commented"
                and isinstance(actor, dict)
                and actor.get("kind") == "owner"
                and "person" not in actor
                and isinstance(data, dict)
                and data.get("answers") == n.event_id
                and data.get("text") == words
            ):
                return True
    except state._ERRORS:
        pass
    return False
